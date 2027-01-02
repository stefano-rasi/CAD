import sys
import time
import base64
import tempfile
import threading
import traceback

from pathlib import Path

import flask
import cadquery as cq
import werkzeug.exceptions

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 5000

MODELS_LIMIT = 5

VIEW_TOLERANCE = 0.01
VIEW_ANGULAR_TOLERANCE = 0.15

EXPORT_TOLERANCE = 0.001
EXPORT_ANGULAR_TOLERANCE = 0.1

app = flask.Flask(__name__)

app.config['TEMPLATES_AUTO_RELOAD'] = True

models = {}

models_lock = threading.Lock()

def model_file(path):
    if '..' in Path(path).parts:
        flask.abort(404)

    return Path('models') / path

def flatten(cq_object):
    if isinstance(cq_object, (tuple, list)):
        for item in cq_object:
            yield from flatten(item)
    else:
        yield cq_object

def local_modules():
    installed = Path(sys.base_prefix).resolve()

    for name, module in list(sys.modules.items()):
        source = getattr(module, '__file__', None)

        if name != '__main__' and source and not Path(source).resolve().is_relative_to(installed):
            yield name, Path(source).resolve()

def run_model(file):
    objects = []

    def show_object(cq_object, color=None, opacity=None, edges=True):
        for item in flatten(cq_object):
            objects.append({
                'color': color,
                'edges': edges,
                'opacity': opacity,
                'cq_object': item
            })

    directory = file.resolve().parent

    for name, _ in list(local_modules()):
        del sys.modules[name]

    code = compile(file.read_text(), str(file), 'exec')

    search_path = list(sys.path)

    sys.path.insert(0, str(directory))

    try:
        exec(code, {
            'cq': cq,
            '__name__': '__main__',
            '__file__': str(file.absolute()),
            'show_object': show_object
        })
    finally:
        sys.path[:] = search_path

    return objects

def modified_times(sources):
    return {source: source.stat().st_mtime_ns if source.exists() else None for source in sources}

def load_model(path):
    models.pop(path, None)

    file = model_file(path)

    started = time.time_ns()

    objects = run_model(file)

    times = modified_times({file.resolve(), *(source for _, source in local_modules())})

    if all(modified is not None and modified <= started for modified in times.values()):
        models[path] = {'times': times, 'objects': objects}

    while len(models) > MODELS_LIMIT:
        del models[next(iter(models))]

    return objects

def exported_model(path):
    model = models.get(path)

    if model is None or modified_times(model['times']) != model['times']:
        return load_model(path)

    models[path] = models.pop(path)

    return model['objects']

def unmeshed(cq_object):
    if isinstance(cq_object, cq.Shape):
        return cq_object.copy()

    return [shape.copy() for shape in cq_object]

def to_stl(cq_object, tolerance, angular_tolerance):
    with tempfile.TemporaryDirectory() as directory:
        stl_file = Path(directory) / 'object.stl'

        cq.exporters.export(
            cq_object,
            str(stl_file),
            tolerance=tolerance,
            angularTolerance=angular_tolerance
        )

        return stl_file.read_bytes()

@app.route('/styles/<path:path>')
def styles(path):
    return flask.send_from_directory('styles', path)

@app.route('/models/<path:path>')
def viewer(path):
    return flask.render_template('viewer.html', path=path)

@app.route('/stl/models/<path:path>')
def stl(path):
    try:
        with models_lock:
            objects = load_model(path)

            stls = [to_stl(obj['cq_object'], VIEW_TOLERANCE, VIEW_ANGULAR_TOLERANCE) for obj in objects]
    except Exception:
        return traceback.format_exc(), 500

    return [
        {
            'color': obj['color'],
            'edges': obj['edges'],
            'opacity': obj['opacity'],
            'stl_base64': base64.b64encode(stl).decode('utf-8')
        }
        for obj, stl in zip(objects, stls)
    ]

@app.route('/export/<int:index>/models/<path:path>')
def export(index, path):
    try:
        with models_lock:
            objects = exported_model(path)

            if index >= len(objects):
                flask.abort(404)

            stl = to_stl(unmeshed(objects[index]['cq_object']), EXPORT_TOLERANCE, EXPORT_ANGULAR_TOLERANCE)
    except werkzeug.exceptions.HTTPException:
        raise
    except Exception:
        return traceback.format_exc(), 500

    filename = f'{Path(path).stem}-{index + 1}.stl'

    return flask.Response(
        stl,
        headers={'Content-Disposition': f'attachment; filename="{filename}"'},
        mimetype='model/stl'
    )

if __name__ == '__main__':
    app.run(port=PORT)
