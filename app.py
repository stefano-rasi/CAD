import sys
import base64
import tempfile
import threading
import traceback

from pathlib import Path

import flask
import cadquery as cq

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 5000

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

def run_model(file):
    objects = []

    def show_object(cq_object, color=None, opacity=None):
        for item in flatten(cq_object):
            objects.append({
                'color': color,
                'opacity': opacity,
                'cq_object': item
            })

    directory = file.resolve().parent

    for name, module in list(sys.modules.items()):
        source = getattr(module, '__file__', None)

        if source and Path(source).resolve().parent == directory:
            del sys.modules[name]

    code = compile(file.read_text(), str(file), 'exec')

    sys.path.insert(0, str(directory))

    try:
        exec(code, {
            'cq': cq,
            '__name__': '__main__',
            '__file__': str(file.absolute()),
            'show_object': show_object
        })
    finally:
        sys.path.remove(str(directory))

    return objects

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

def unmeshed(cq_object):
    if isinstance(cq_object, cq.Shape):
        return cq_object.copy()

    return [shape.copy() for shape in cq_object if isinstance(shape, cq.Shape)]

def signature(file):
    return tuple(
        (source.name, source.stat().st_mtime_ns)
        for source in sorted(file.resolve().parent.glob('*.py'))
    )

def load_model(path):
    file = model_file(path)

    current = signature(file)

    model = models.get(path)

    if model is None or model['signature'] != current:
        objects = run_model(file)

        model = {
            'signature': current,
            'objects': objects,
            'view_stls': [to_stl(obj['cq_object'], VIEW_TOLERANCE, VIEW_ANGULAR_TOLERANCE) for obj in objects],
            'export_stls': {}
        }

        models[path] = model

    return model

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
            model = load_model(path)
    except Exception:
        return traceback.format_exc(), 500

    return [
        {
            'color': obj['color'],
            'opacity': obj['opacity'],
            'stl_base64': base64.b64encode(stl).decode('utf-8')
        }
        for obj, stl in zip(model['objects'], model['view_stls'])
    ]

@app.route('/export/<int:index>/models/<path:path>')
def export(index, path):
    try:
        with models_lock:
            model = load_model(path)
    except Exception:
        return traceback.format_exc(), 500

    if index >= len(model['objects']):
        flask.abort(404)

    try:
        with models_lock:
            if index not in model['export_stls']:
                model['export_stls'][index] = to_stl(
                    unmeshed(model['objects'][index]['cq_object']),
                    EXPORT_TOLERANCE,
                    EXPORT_ANGULAR_TOLERANCE
                )

            stl = model['export_stls'][index]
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
