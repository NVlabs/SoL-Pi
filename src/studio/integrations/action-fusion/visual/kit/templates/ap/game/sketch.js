// SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
// SPDX-License-Identifier: MIT
// Plays the sprite animation exported from the Aseprite source: frames in the atlas JSON's order, each for its own
// duration (looping), trim offsets honoured, integer scale with nearest-neighbour pixels. Test hook: window.renderAt(t)
// draws the scene for time t seconds synchronously.

// ---- EDIT for your game -----------------------------------------------------------------------------------------
const WIDTH = 320, HEIGHT = 180;   // canvas size in px (pixel density 1)
const SCALE = 2;                   // sprite pixel -> SCALE x SCALE screen pixels
function drawBackground() {        // everything behind the sprite
  background("#202020");
}
function spriteAnchor(t) {         // where the bottom-centre of the sprite canvas stands at time t (screen px)
  return { x: WIDTH / 2, y: HEIGHT };
}
// -----------------------------------------------------------------------------------------------------------------

let sheet, data, frames = [], starts = [], cycle = 0, T = 0;
function preload() { sheet = loadImage("__PNG_REL__"); data = loadJSON("__JSON_REL__"); }
function setup() {
  pixelDensity(1);
  createCanvas(WIDTH, HEIGHT);
  noSmooth();
  frames = Array.isArray(data.frames) ? data.frames : Object.values(data.frames);
  for (const f of frames) { starts.push(cycle); cycle += f.duration; }
  window.renderAt = (t) => { T = +t || 0; redraw(); };
  window.gameReady = true;
  noLoop();
  redraw();
}
function frameAt(t) {
  const ms = ((t * 1000) % cycle + cycle) % cycle;
  let k = 0;
  while (k + 1 < frames.length && starts[k + 1] <= ms) k++;
  return k;
}
function draw() {
  drawBackground();
  const f = frames[frameAt(T)];
  const r = f.frame, o = f.spriteSourceSize, s = f.sourceSize;
  const a = spriteAnchor(T);
  const x0 = Math.round(a.x - (s.w * SCALE) / 2), y0 = Math.round(a.y - s.h * SCALE);
  image(sheet, x0 + o.x * SCALE, y0 + o.y * SCALE, r.w * SCALE, r.h * SCALE, r.x, r.y, r.w, r.h);
}
