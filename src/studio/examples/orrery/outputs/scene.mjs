// SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
// SPDX-License-Identifier: MIT
// An orrery of nested brass hoops. One clock drives each orbit and its note.
import * as T from "three";

export default function stage(canvas, { width, height, fps, frames, cues }) {
  const g = new T.WebGLRenderer({ canvas, antialias: true });
  const world = new T.Scene(), camera = new T.PerspectiveCamera(36, width / height, .05, 60);
  const tau = Math.PI * 2, up = new T.Vector3(0, 1, 0);
  world.background = new T.Color(0x071222);
  world.fog = new T.FogExp2(0x071222, .054);
  const alloy = (color, m = .68) => new T.MeshStandardMaterial({ color, metalness: m, roughness: .26 });
  const gold = alloy(0xfbc684), blue = alloy(0x235465), ebony = alloy(0x12202f);
  const lit = color => new T.MeshBasicMaterial({ color });
  const white = lit(0xffefd2), cyan = lit(0x73ecee);
  function mesh(parent, geo, material, x = 0, y = 0, z = 0) {
    const m = new T.Mesh(geo, material);
    parent.add(m);
    m.position.set(x, y, z);
    return m;
  }
  function ring(parent, r, tube, color, y = 0) {
    const m = mesh(parent, new T.TorusGeometry(r, tube, 10, 128), color, 0, y);
    m.rotation.x = Math.PI / 2;
    return m;
  }
  function light(color, power, x, y, z) {
    const l = new T.DirectionalLight(color, power);
    l.position.set(x, y, z);
    world.add(l);
  }
  light(0xffd39c, 3.5, 5, 6, 1);
  light(0x74dfff, 4.2, -5, 4, -5);
  light(0xffedd5, 1.7, 1, -1, 4);
  world.add(new T.HemisphereLight(0xc6f8ff, 0x95705a, 1.3));
  const beacon = new T.PointLight(0xffb254, 12);
  world.add(beacon);

  for (const [r, y, h, mat] of [[12,-2.56,.16,ebony],[2.4,-2.4,.18,blue],[2.28,-2.26,.12,ebony],
                                [1.88,-2.17,.08,gold],[1.85,-2.07,.14,blue],[1.63,-1.98,.09,ebony]]) {
    mesh(world, new T.CylinderGeometry(r, r, h, 96), mat, 0, y);
    ring(world, r, .016, gold, y + h / 2);
  }
  for (let i = 0; i < 84; ++i) {
    const a = i * tau / 84, r = 7.4;
    if (Math.cos(a) > .4) continue; // keep the dolly arc clear of the colonnade
    mesh(world, new T.CylinderGeometry(.14,.16,14,12), i%7 ? ebony : blue,
         r*Math.sin(a), 3, r*Math.cos(a));
    if (!(i%3)) mesh(world, new T.BoxGeometry(.025, 9, .025), i%2 ? gold : cyan,
                      7*Math.sin(a), 3, 7*Math.cos(a));
  }
  for (let i=0; i<9; ++i) ring(world, 2.8 + i*.42, .008, i%3 ? blue : gold, -2.47);
  const sun = mesh(world, new T.IcosahedronGeometry(.43, 2), white);
  const mask = document.createElement("canvas");
  mask.width = mask.height = 256;
  const ctx = mask.getContext("2d"), lightFalloff = ctx.createRadialGradient(128,128,0,128,128,128);
  lightFalloff.addColorStop(0, "#fff1c2");
  lightFalloff.addColorStop(.3, "#ffb44c6b");
  lightFalloff.addColorStop(1, "#c8670b00");
  ctx.fillStyle = lightFalloff;
  ctx.fillRect(0, 0, 256, 256);
  const glow = new T.Sprite(new T.SpriteMaterial({
    map: new T.CanvasTexture(mask), blending: T.AdditiveBlending, transparent: true, depthWrite: false
  }));
  glow.scale.setScalar(3.1);
  world.add(glow);
  const dust = new T.BufferGeometry();
  const positions = [];
  for (let i=0; i<1700; i++) {
    const a = i*2.39996, r = 2.4 + (i*349 % 113)/27;
    positions.push(r*Math.sin(a), 6*((i*541 % 1709)/1709)-2.4, r*Math.cos(a));
  }
  dust.setAttribute("position", new T.Float32BufferAttribute(positions,3));
  const stars = new T.Points(dust, new T.PointsMaterial({
    color: 0xffdaa2, size: .016, opacity: .43, transparent: true, depthWrite: false
  }));
  world.add(stars);
  const cage = new T.LineSegments(new T.EdgesGeometry(new T.IcosahedronGeometry(.56, 1)),
                                   new T.LineBasicMaterial({ color: 0xf7be6b }));
  world.add(cage);
  const trains = Array.from({length: 5}, (_, i) => {
    const pivot = new T.Group(), r = .86 + i * .245;
    world.add(pivot);
    ring(pivot, r, .024, gold);
    ring(pivot, r - .045, .009, i%2 ? blue : cyan);
    const body = mesh(pivot, new T.SphereGeometry(.105 + .014*i, 24, 18), i%2 ? gold : blue, r);
    ring(body, .16+.014*i, .012, i%2 ? white : gold).rotation.x = 1.1;
    mesh(pivot, new T.SphereGeometry(.068, 12, 8), white, -r);
    return pivot;
  });
  const marks = new T.InstancedMesh(new T.BoxGeometry(.015,.022,.11), gold, 120);
  for (let i=0; i<120; ++i) {
    const m = new T.Object3D();
    m.rotation.y = i*tau/120;
    m.translateZ(2.1);
    m.position.y = -2.19;
    if (!(i%5)) m.scale.z = 2;
    m.updateMatrix();
    marks.setMatrixAt(i, m.matrix);
  }
  world.add(marks);
  return t => {
    const u = t * fps / frames, arc = 1.35 * u - .48;
    const strike = Math.exp(-8 * (t - cues.filter(c => c <= t).at(-1)));
    const distance = 6.95 + 1.65 * (.5 - .5 * Math.cos(Math.PI * u));
    camera.position.set(Math.sin(arc)*distance, .38 + 2.4*u, Math.cos(arc)*distance);
    camera.lookAt(0, -.08, 0);
    stars.rotation.y = .047*t;
    glow.material.opacity = .6 + .38*strike;
    beacon.intensity = 12 + 10*strike;
    sun.scale.setScalar(1 + .07*strike);
    cage.rotation.set(.5*t, t, .25);
    trains.forEach((p, i) => {
      p.rotation.set(.38 + .23*i, .4*i + (.21 - .045*i)*t, (.58*i - 1)*.8, "YXZ");
      p.rotateOnAxis(up, tau*u*(i%2 ? -1 : 1)*(1.45-.19*i) + i*2.4);
    });
    g.render(world, camera);
  };
}
