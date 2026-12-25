// SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
// SPDX-License-Identifier: MIT
// Web viewer for the asset exported from the source file: loads the glTF, plays its animation on one time base, and
// offers every camera in the file as a preset (name, placement, lens). Test hooks: window.cameraNames and
// window.renderAt(t, camera), which draws the frame for time t seconds from that preset synchronously.
import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";

// ---- EDIT for your page -----------------------------------------------------------------------------------------
const WIDTH = 960, HEIGHT = 540;   // canvas size in px (pixel ratio 1)
const BACKGROUND = "#202020";      // flat background colour
const LOOP = true;                 // true: the clip repeats; false: it holds its last pose after it ends
function addLights(scene) {        // placeholder lights: light the scene for your page
  scene.add(new THREE.AmbientLight(0xffffff, 0.5));
  const key = new THREE.DirectionalLight(0xffffff, 1.0);
  key.position.set(5, 10, 7.5);
  scene.add(key);
}
// -----------------------------------------------------------------------------------------------------------------

const canvas = document.getElementById("view");
const renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
renderer.setPixelRatio(1);
renderer.setSize(WIDTH, HEIGHT, false);
renderer.outputColorSpace = THREE.SRGBColorSpace;
const scene = new THREE.Scene();
scene.background = new THREE.Color(BACKGROUND);
addLights(scene);

const gltf = await new GLTFLoader().loadAsync("__ASSET_REL__");
scene.add(gltf.scene);
gltf.scene.updateMatrixWorld(true);
const cams = {};
gltf.scene.traverse((o) => { if (o.isCamera) { o.aspect = WIDTH / HEIGHT; o.updateProjectionMatrix(); cams[o.name] = o; } });
const mixer = new THREE.AnimationMixer(gltf.scene);
const actions = gltf.animations.map((c) => {
  const a = mixer.clipAction(c);
  if (LOOP) a.setLoop(THREE.LoopRepeat); else { a.setLoop(THREE.LoopOnce); a.clampWhenFinished = true; }
  return a;
});
const dur = Math.max(0, ...gltf.animations.map((c) => c.duration));

window.cameraNames = Object.keys(cams);
let current = window.cameraNames[0];
window.renderAt = (t, cam) => {
  if (cam !== undefined) current = cam;
  for (const a of actions) { a.reset(); a.play(); }
  const tt = Math.max(+t || 0, 0);
  mixer.setTime(LOOP || dur === 0 ? tt : Math.min(tt, dur));
  gltf.scene.updateMatrixWorld(true);
  renderer.render(scene, cams[current]);
};
window.renderAt(0);
window.viewerReady = true;
const t0 = performance.now();
function loop() { window.renderAt((performance.now() - t0) / 1000); requestAnimationFrame(loop); }
if (!new URLSearchParams(location.search).has("still")) requestAnimationFrame(loop);
