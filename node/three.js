import * as THREE from 'three';

import { STLLoader } from "three/examples/jsm/loaders/STLLoader.js";

import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";

import { toCreasedNormals } from "three/examples/jsm/utils/BufferGeometryUtils.js";

const CREASE_ANGLE = Math.PI / 6;

window.THREE = THREE;

window.STLLoader = STLLoader;

STLLoader.prototype.parseBase64 = function(base64String) {
    let binaryString = atob(base64String);

    let uint8Array = Uint8Array.from(binaryString, c => c.charCodeAt(0));

    return toCreasedNormals(new STLLoader().parse(uint8Array.buffer), CREASE_ANGLE);
};

window.OrbitControls = OrbitControls;