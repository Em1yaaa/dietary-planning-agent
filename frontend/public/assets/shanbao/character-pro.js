/* 精雕版自主走动 3D 膳宝（Scheme-A 宋韵玉瓷暖金定制版）
 * 融合工作室柔光箱 PBR 材质 + 无接缝软陶精雕造型 + 原版青瓷盘自主迈步/转身/跳跃/挥手双腿 IK 步态。
 */
(() => {
  const T = window.THREE;
  if (!T) return;

  const TAU = Math.PI * 2;
  const clamp = (v, a = 0, b = 1) => Math.max(a, Math.min(b, v));
  // C2 五次平滑缓动：起止加速度均为 0，迈步/抬手/转身更丝滑无顿挫
  const ease = (v) => { const x = clamp(v); return x * x * x * (x * (x * 6 - 15) + 10); };
  const damp = (cur, dst, speed, dt) => cur + (dst - cur) * (1 - Math.exp(-speed * dt));

  // 程序化工作室柔光箱环境贴图（盲盒级柔和陶瓷与金属高光）
  function createStudioEnv(renderer) {
    const pmrem = new T.PMREMGenerator(renderer);
    const envScene = new T.Scene();
    envScene.background = new T.Color('#ece8de');
    const panel = (hex, intensity) =>
      new T.MeshBasicMaterial({ color: new T.Color(hex).multiplyScalar(intensity) });

    const top = new T.Mesh(new T.PlaneGeometry(14, 14), panel('#fff7ea', 1.25));
    top.position.set(0, 8, 2); top.rotation.x = Math.PI / 2; envScene.add(top);

    const keyP = new T.Mesh(new T.PlaneGeometry(10, 10), panel('#fff0d8', 1.15));
    keyP.position.set(-8, 3, 6); keyP.lookAt(0, 1.2, 0); envScene.add(keyP);

    const rimP = new T.Mesh(new T.PlaneGeometry(9, 9), panel('#d8f5e8', 1.3));
    rimP.position.set(7, 4, -6); rimP.lookAt(0, 1.2, 0); envScene.add(rimP);

    const bounce = new T.Mesh(new T.PlaneGeometry(16, 16), panel('#e6d4be', 0.7));
    bounce.position.set(0, -5, 0); bounce.rotation.x = -Math.PI / 2; envScene.add(bounce);

    const rt = pmrem.fromScene(envScene, 0.04);
    pmrem.dispose();
    return rt.texture;
  }

  function makeMats() {
    const vinyl = (color, opts = {}) =>
      new T.MeshPhysicalMaterial({
        color,
        roughness: opts.roughness ?? 0.46,
        metalness: opts.metalness ?? 0.0,
        clearcoat: opts.clearcoat ?? 0.14,
        clearcoatRoughness: opts.clearcoatRoughness ?? 0.42,
        sheen: opts.sheen ?? 0.3,
        sheenRoughness: 0.65,
        sheenColor: new T.Color(opts.sheenColor ?? '#fff5ea'),
        vertexColors: Boolean(opts.vertexColors),
        side: opts.doubleSide ? T.DoubleSide : T.FrontSide,
      });

    return {
      skin: vinyl('#f7be95', { roughness: 0.44, clearcoat: 0.1, sheen: 0.34, sheenColor: '#ffe0cc' }),
      earIn: vinyl('#e29277', { roughness: 0.54, clearcoat: 0.05 }),
      hair: vinyl('#ffffff', { vertexColors: true, roughness: 0.40, clearcoat: 0.24, sheen: 0.32, sheenColor: '#cbe68f' }),
      leaf1: vinyl('#5e9632', { roughness: 0.32, clearcoat: 0.35, doubleSide: true }),
      leaf2: vinyl('#75ad3f', { roughness: 0.30, clearcoat: 0.38, doubleSide: true }),
      vein: vinyl('#add46b', { roughness: 0.35, clearcoat: 0.25 }),
      dew: new T.MeshPhysicalMaterial({
        color: '#f3fff9', roughness: 0.04, metalness: 0.05, clearcoat: 1.0, transparent: true, opacity: 0.9,
      }),
      sclera: vinyl('#fff9ee', { roughness: 0.16, clearcoat: 0.9, clearcoatRoughness: 0.06 }),
      iris: vinyl('#422218', { roughness: 0.08, clearcoat: 1.0, clearcoatRoughness: 0.04 }),
      pupil: vinyl('#1b0d09', { roughness: 0.05, clearcoat: 1.0, clearcoatRoughness: 0.03 }),
      amberRing: vinyl('#a86838', { roughness: 0.22, clearcoat: 0.6 }),
      catchlight: new T.MeshBasicMaterial({ color: '#ffffff' }),
      brow: vinyl('#4d2e1f', { roughness: 0.45 }),
      mouthIn: vinyl('#622e22', { roughness: 0.42 }),
      tongue: vinyl('#e67b6a', { roughness: 0.34, clearcoat: 0.25 }),
      shirt: vinyl('#f8ebd1', { roughness: 0.56, clearcoat: 0.05, sheen: 0.42 }),
      overall: vinyl('#227048', { roughness: 0.50, clearcoat: 0.08, sheen: 0.38, sheenColor: '#63b588' }),
      pocket: vinyl('#185837', { roughness: 0.54, clearcoat: 0.06 }),
      stitch: vinyl('#c5e0a8', { roughness: 0.48 }),
      gold: new T.MeshPhysicalMaterial({
        color: '#e5b254', roughness: 0.2, metalness: 0.72, clearcoat: 0.7, clearcoatRoughness: 0.12,
      }),
      petal: vinyl('#fffdf4', { roughness: 0.26, clearcoat: 0.5 }),
      yolk: vinyl('#f0ab2d', { roughness: 0.2, clearcoat: 0.65 }),
      sock: vinyl('#f8efe0', { roughness: 0.60, sheen: 0.35 }),
      shoeUpper: vinyl('#8a654a', { roughness: 0.46, clearcoat: 0.16 }),
      shoeSole: vinyl('#5c4130', { roughness: 0.58 }),
      shoeToe: vinyl('#f7ecd6', { roughness: 0.34, clearcoat: 0.3 }),
      // 宋韵玉瓷描金圆盘
      dish: new T.MeshPhysicalMaterial({
        color: '#dfe9e1', roughness: 0.16, metalness: 0.04, clearcoat: 0.92, clearcoatRoughness: 0.09,
      }),
      dishRim: new T.MeshPhysicalMaterial({
        color: '#c69348', roughness: 0.24, metalness: 0.76, clearcoat: 0.65,
      }),
    };
  }

  function group(parent, x = 0, y = 0, z = 0) {
    const g = new T.Group(); g.position.set(x, y, z); parent.add(g); return g;
  }

  function sculptedHeadGeo() {
    const geo = new T.SphereGeometry(1, 72, 54);
    const p = geo.attributes.position;
    for (let i = 0; i < p.count; i++) {
      let x = p.getX(i), y = p.getY(i), z = p.getZ(i);
      const cheekBoost = Math.exp(-Math.pow((y + 0.24) * 2.4, 2)) * 0.092;
      const chinTuck = y < -0.55 ? (y + 0.55) * 0.12 : 0;
      x *= 0.805 + cheekBoost + chinTuck;
      y *= 0.685;
      z *= 0.665 + cheekBoost * 0.52;
      if (y > 0.2 && z > 0) z *= 0.96;
      p.setXYZ(i, x, y, z);
    }
    geo.computeVertexNormals();
    return geo;
  }

  function sculptedSproutHairGeo() {
    const locks = [
      [0, 0.38, -0.10, 1.03, 0.74, 0.76, 0],
      [-0.84, 0.20, -0.04, 0.29, 0.42, 0.42, -0.22],
      [0.83, 0.19, -0.05, 0.30, 0.42, 0.42, 0.20],
      [-0.66, 0.30, 0.34, 0.41, 0.43, 0.39, -0.28],
      [0.66, 0.29, 0.33, 0.41, 0.44, 0.39, 0.30],
      [-0.42, 0.56, 0.38, 0.42, 0.39, 0.35, -0.34],
      [0.31, 0.60, 0.36, 0.47, 0.38, 0.36, 0.24],
      [-0.04, 0.43, 0.49, 0.51, 0.41, 0.39, -0.14],
      [0, 0.68, -0.02, 0.62, 0.34, 0.54, 0],
    ].map(([x, y, z, w, h, d, r]) => ({
      x, y, z, w, h, d, c: Math.cos(r), s: Math.sin(r), scale: Math.min(w, h, d),
    }));

    function sdf(x, y, z) {
      let nearest = 10;
      const k = 0.125;
      for (const l of locks) {
        const dx = x - l.x, dy = y - l.y, dz = z - l.z;
        const u = (dx * l.c + dy * l.s) / l.w;
        const v = (dy * l.c - dx * l.s) / l.h;
        const dist = (Math.sqrt(u * u + v * v + (dz * dz) / (l.d * l.d)) - 1) * l.scale;
        const h = Math.max(0, k - Math.abs(nearest - dist));
        nearest = Math.min(nearest, dist) - (h * h) / (4 * k);
      }
      return nearest;
    }

    const geo = new T.SphereGeometry(1, 108, 74);
    const p = geo.attributes.position, normals = geo.attributes.normal;
    const colors = [], deep = new T.Color('#42742a'), mid = new T.Color('#6ca33c'), tip = new T.Color('#9ccb5f'), tmp = new T.Color();
    for (let i = 0; i < p.count; i++) {
      const dx = p.getX(i), dy = p.getY(i), dz = p.getZ(i);
      let lo = 0, hi = 1.85;
      for (let j = 0; j < 14; j++) {
        const m = (lo + hi) * 0.5;
        if (sdf(dx * m, 0.40 + dy * m, -0.05 + dz * m) < 0) lo = m; else hi = m;
      }
      const x = dx * lo, y = 0.40 + dy * lo, z = -0.05 + dz * lo, e = 0.0015;
      p.setXYZ(i, x, y, z);
      const n = new T.Vector3(
        sdf(x + e, y, z) - sdf(x - e, y, z),
        sdf(x, y + e, z) - sdf(x, y - e, z),
        sdf(x, y, z + e) - sdf(x, y, z - e)
      ).normalize();
      normals.setXYZ(i, n.x, n.y, n.z);
      const hGrad = clamp((y + 0.15) * 0.72 + n.y * 0.22);
      if (hGrad < 0.55) tmp.copy(deep).lerp(mid, hGrad / 0.55);
      else tmp.copy(mid).lerp(tip, (hGrad - 0.55) / 0.45);
      colors.push(tmp.r, tmp.g, tmp.b);
    }
    geo.setAttribute('color', new T.Float32BufferAttribute(colors, 3));
    return geo;
  }

  function buildLeaf(mats, width, length, mat) {
    const g = new T.Group();
    const pos = [], idx = [], segU = 24, segV = 18;
    for (let i = 0; i <= segU; i++) {
      const t = i / segU;
      const swell = Math.pow(Math.max(0.0001, Math.sin(Math.PI * t)), 0.78);
      for (let j = 0; j <= segV; j++) {
        const a = (j / segV) * TAU;
        pos.push(width * swell * Math.cos(a), length * t, 0.15 * t * t + width * 0.28 * swell * Math.sin(a));
        if (i < segU && j < segV) {
          const k = i * (segV + 1) + j;
          idx.push(k, k + segV + 1, k + 1, k + 1, k + segV + 1, k + segV + 2);
        }
      }
    }
    const geo = new T.BufferGeometry();
    geo.setAttribute('position', new T.Float32BufferAttribute(pos, 3));
    geo.setIndex(idx);
    geo.computeVertexNormals();
    const leafMesh = new T.Mesh(geo, mat);
    leafMesh.castShadow = true;
    g.add(leafMesh);
    const veinCurve = new T.CatmullRomCurve3([
      new T.Vector3(0, 0.04, 0.025),
      new T.Vector3(0, length * 0.42, width * 0.29 + 0.02),
      new T.Vector3(0, length * 0.74, width * 0.24 + 0.07),
      new T.Vector3(0, length * 0.92, 0.13),
    ]);
    g.add(new T.Mesh(new T.TubeGeometry(veinCurve, 20, 0.0085, 8, false), mats.vein));
    return g;
  }

  function buildBlush(side) {
    const c = document.createElement('canvas'); c.width = c.height = 96;
    const ctx = c.getContext('2d');
    const g = ctx.createRadialGradient(48, 48, 2, 48, 48, 46);
    g.addColorStop(0, 'rgba(244, 118, 102, 0.62)');
    g.addColorStop(0.55, 'rgba(244, 134, 116, 0.34)');
    g.addColorStop(1, 'rgba(244, 134, 116, 0)');
    ctx.fillStyle = g; ctx.fillRect(0, 0, 96, 96);
    const tex = new T.CanvasTexture(c); tex.colorSpace = T.SRGBColorSpace;
    const geo = new T.PlaneGeometry(0.32, 0.17, 12, 8);
    const pos = geo.attributes.position;
    for (let i = 0; i < pos.count; i++) {
      const x = side * 0.48 + pos.getX(i), y = -0.25 + pos.getY(i);
      const z = 0.05 + 0.67 * Math.sqrt(Math.max(0, 1 - (x / 0.84) ** 2 - ((y + 0.02) / 0.70) ** 2));
      pos.setXYZ(i, x, y, z + 0.008);
    }
    return new T.Mesh(geo, new T.MeshBasicMaterial({ map: tex, transparent: true, depthWrite: false }));
  }

  const thighLength = 0.245, shinLength = 0.23, cycle = 18;

  function buildCharacter(scene, mats) {
    const root = group(scene), pelvis = group(root), chest = group(pelvis, 0, 0.94, 0);
    const body = group(chest, 0, -0.94, 0), head = group(body, 0, 2.11, 0.02);
    const sphereHi = new T.SphereGeometry(1, 36, 28);

    // 精雕无接缝上衣躯干
    const torsoPts = [
      [0.01, 0.68], [0.24, 0.70], [0.45, 0.82], [0.47, 1.06],
      [0.44, 1.30], [0.36, 1.46], [0.22, 1.54], [0.01, 1.56],
    ].map(([r, y]) => new T.Vector2(r, y));
    const shirtMesh = new T.Mesh(new T.LatheGeometry(torsoPts, 56), mats.shirt);
    shirtMesh.scale.set(1, 1, 0.78); shirtMesh.castShadow = true; shirtMesh.receiveShadow = true;
    body.add(shirtMesh);

    const collar = new T.Mesh(new T.TorusGeometry(0.23, 0.052, 16, 40), mats.shirt);
    collar.position.set(0, 1.52, 0.02); collar.rotation.x = Math.PI / 2; collar.scale.set(1.06, 0.86, 1);
    body.add(collar);

    // 翡翠背带裤骨盆一体造型
    const pantsPts = [
      [0.01, 0.56], [0.25, 0.58], [0.46, 0.68], [0.505, 0.85],
      [0.485, 1.02], [0.445, 1.06], [0.01, 1.05],
    ].map(([r, y]) => new T.Vector2(r, y));
    const pants = new T.Mesh(new T.LatheGeometry(pantsPts, 56), mats.overall);
    pants.scale.set(1, 1, 0.80); pants.castShadow = true; pants.receiveShadow = true;
    pelvis.add(pants);

    // 胸兜 + 口袋 + 明线 + 嫩叶徽章
    const bib = new T.Mesh(sphereHi, mats.overall);
    bib.position.set(0, 1.05, 0.245); bib.scale.set(0.355, 0.275, 0.14); bib.castShadow = true;
    body.add(bib);

    const pocket = new T.Mesh(sphereHi, mats.pocket);
    pocket.position.set(0, 1.01, 0.362); pocket.scale.set(0.18, 0.115, 0.026);
    body.add(pocket);

    const stitchCurve = new T.CatmullRomCurve3([
      new T.Vector3(-0.136, 1.055, 0.38), new T.Vector3(0, 1.042, 0.398), new T.Vector3(0.136, 1.055, 0.38),
    ]);
    body.add(new T.Mesh(new T.TubeGeometry(stitchCurve, 20, 0.0085, 8, false), mats.stitch));

    const pocketLeaf = new T.Mesh(sphereHi, mats.stitch);
    pocketLeaf.position.set(0.015, 0.998, 0.39); pocketLeaf.scale.set(0.054, 0.022, 0.009); pocketLeaf.rotation.z = 0.44;
    body.add(pocketLeaf);

    // 贴身曲线背带 + 拉丝金扣
    for (const s of [-1, 1]) {
      const strapCurve = new T.CatmullRomCurve3([
        new T.Vector3(s * 0.225, 1.18, 0.33),
        new T.Vector3(s * 0.265, 1.42, 0.19),
        new T.Vector3(s * 0.245, 1.49, -0.05),
        new T.Vector3(s * 0.215, 1.28, -0.28),
        new T.Vector3(s * 0.20, 1.02, -0.34),
      ]);
      const strap = new T.Mesh(new T.TubeGeometry(strapCurve, 28, 0.046, 12, false), mats.overall);
      strap.castShadow = true; body.add(strap);

      const btn = new T.Mesh(new T.CylinderGeometry(0.044, 0.044, 0.024, 28), mats.gold);
      btn.position.set(s * 0.222, 1.19, 0.345); btn.rotation.x = Math.PI / 2 - 0.18;
      body.add(btn);
    }

    // 6 瓣小雏菊胸针
    const pin = group(body, -0.23, 1.29, 0.315);
    pin.rotation.y = -0.22;
    for (let k = 0; k < 6; k++) {
      const a = (k / 6) * TAU;
      const pet = new T.Mesh(sphereHi, mats.petal);
      pet.position.set(Math.sin(a) * 0.042, Math.cos(a) * 0.042, 0);
      pet.scale.set(0.035, 0.035, 0.018); pin.add(pet);
    }
    const yolk = new T.Mesh(sphereHi, mats.yolk);
    yolk.position.set(0, 0, 0.017); yolk.scale.set(0.037, 0.037, 0.019); pin.add(yolk);

    // 头部 + 卷发 + 双嫩芽露珠 + 高光大眼
    const headMesh = new T.Mesh(sculptedHeadGeo(), mats.skin);
    headMesh.castShadow = true; headMesh.receiveShadow = true; head.add(headMesh);
    for (const s of [-1, 1]) {
      const ear = new T.Mesh(sphereHi, mats.skin);
      ear.position.set(s * 0.775, -0.10, 0.05); ear.scale.set(0.13, 0.155, 0.12); ear.castShadow = true; head.add(ear);
      const earIn = new T.Mesh(sphereHi, mats.earIn);
      earIn.position.set(s * 0.812, -0.11, 0.125); earIn.scale.set(0.064, 0.08, 0.034); head.add(earIn);
    }

    const hairMesh = new T.Mesh(sculptedSproutHairGeo(), mats.hair);
    hairMesh.castShadow = true; hairMesh.receiveShadow = true; head.add(hairMesh);

    const sprout = group(head, 0, 1.03, -0.02);
    const stem = new T.Mesh(new T.CapsuleGeometry(0.036, 0.08, 10, 16), mats.leaf1);
    stem.position.set(0, 0.045, 0); sprout.add(stem);
    const leafR = buildLeaf(mats, 0.128, 0.38, mats.leaf1);
    leafR.position.set(0.008, 0.052, 0); leafR.rotation.set(0.05, -0.2, -0.74); sprout.add(leafR);
    const leafL = buildLeaf(mats, 0.162, 0.46, mats.leaf2);
    leafL.position.set(-0.008, 0.046, -0.004); leafL.rotation.set(0.04, 0.24, 0.70); sprout.add(leafL);
    const dew = new T.Mesh(sphereHi, mats.dew);
    dew.position.set(-0.054, 0.29, 0.068); dew.scale.set(0.032, 0.036, 0.026); leafL.add(dew);

    const eyelids = [];
    const brows = [];
    for (const s of [-1, 1]) {
      const eye = group(head, s * 0.295, -0.115, 0.625);
      eye.rotation.y = s * 0.30; eye.scale.x = 1.08; eyelids.push(eye);

      const sclera = new T.Mesh(sphereHi, mats.sclera); sclera.scale.set(0.142, 0.165, 0.060); eye.add(sclera);
      const iris = new T.Mesh(sphereHi, mats.iris); iris.position.set(0, 0.002, 0.023); iris.scale.set(0.12, 0.15, 0.055); eye.add(iris);
      const amber = new T.Mesh(sphereHi, mats.amberRing); amber.position.set(0, -0.042, 0.043); amber.scale.set(0.074, 0.055, 0.03); eye.add(amber);
      const pupil = new T.Mesh(sphereHi, mats.pupil); pupil.position.set(0, 0.018, 0.051); pupil.scale.set(0.08, 0.096, 0.035); eye.add(pupil);
      const hi1 = new T.Mesh(sphereHi, mats.catchlight); hi1.position.set(-0.04, 0.068, 0.08); hi1.scale.set(0.035, 0.041, 0.012); eye.add(hi1);
      const hi2 = new T.Mesh(sphereHi, mats.catchlight); hi2.position.set(0.042, -0.048, 0.074); hi2.scale.set(0.016, 0.016, 0.008); eye.add(hi2);

      const browCurve = new T.CatmullRomCurve3([
        new T.Vector3(s * 0.17, 0.13, 0.645), new T.Vector3(s * 0.29, 0.165, 0.62), new T.Vector3(s * 0.40, 0.135, 0.555),
      ]);
      const browMesh = new T.Mesh(new T.TubeGeometry(browCurve, 14, 0.0135, 8, false), mats.brow);
      head.add(browMesh);
      brows.push(browMesh);
      head.add(buildBlush(s));
      for (let i = 0; i < 2; i++) {
        const dot = new T.Mesh(sphereHi, mats.catchlight);
        dot.position.set(s * (0.47 + i * 0.048), -0.252, 0.576 - i * 0.026);
        dot.scale.set(0.010, 0.020, 0.006); dot.rotation.z = -0.45; head.add(dot);
      }
    }

    const nose = new T.Mesh(sphereHi, mats.skin);
    nose.position.set(0, -0.20, 0.678); nose.scale.set(0.038, 0.028, 0.026); head.add(nose);

    const smileShape = new T.Shape();
    smileShape.moveTo(-0.128, 0.03);
    smileShape.bezierCurveTo(-0.095, 0.045, -0.048, 0.014, 0, 0.018);
    smileShape.bezierCurveTo(0.055, 0.014, 0.10, 0.045, 0.128, 0.03);
    smileShape.bezierCurveTo(0.125, -0.088, 0.072, -0.122, 0, -0.118);
    smileShape.bezierCurveTo(-0.07, -0.12, -0.125, -0.076, -0.128, 0.03);
    // 嘴巴锚点置于上唇，开合时下颌自然延展、上唇稳定不漂移
    const mouthRig = group(head, 0, -0.305, 0.638);
    mouthRig.rotation.x = -0.38;
    const mouth = new T.Mesh(
      new T.ExtrudeGeometry(smileShape, { depth: 0.012, bevelEnabled: true, bevelThickness: 0.008, bevelSize: 0.007, bevelSegments: 4 }),
      mats.mouthIn
    );
    mouth.position.set(0, -0.023, 0);
    mouthRig.add(mouth);
    const tongue = new T.Mesh(sphereHi, mats.tongue);
    tongue.position.set(0, -0.076, 0.022); tongue.scale.set(0.074, 0.030, 0.012); mouth.add(tongue);

    // 无接缝铰接四肢（保留双腿 IK 骨骼节点以支持在盘面上自主迈步走动与跃起）
    const arms = [], legs = [];
    for (const s of [-1, 1]) {
      const shoulder = group(body, s * 0.377, 1.325, 0);
      const elbow = group(shoulder, s * 0.072, -0.20, 0);
      const wrist = group(elbow, s * 0.025, -0.155, 0.012);

      const puff = new T.Mesh(sphereHi, mats.shirt);
      puff.position.set(s * 0.055, -0.095, 0); puff.scale.set(0.168, 0.168, 0.172); puff.castShadow = true; shoulder.add(puff);
      const upperArm = new T.Mesh(new T.CapsuleGeometry(0.094, 0.12, 14, 24), mats.skin);
      upperArm.position.set(s * 0.045, -0.16, 0); upperArm.castShadow = true; shoulder.add(upperArm);
      const foreArm = new T.Mesh(new T.CapsuleGeometry(0.088, 0.10, 14, 24), mats.skin);
      foreArm.position.set(0, -0.07, 0); foreArm.castShadow = true; elbow.add(foreArm);
      const hand = new T.Mesh(sphereHi, mats.skin);
      hand.position.set(s * 0.005, -0.035, 0.008); hand.scale.set(0.106, 0.102, 0.108); hand.castShadow = true; wrist.add(hand);
      const thumb = new T.Mesh(sphereHi, mats.skin);
      thumb.position.set(-s * 0.052, -0.025, 0.078); thumb.scale.set(0.046, 0.056, 0.046); wrist.add(thumb);
      arms.push({ side: s, shoulder, elbow, wrist });

      const hip = group(pelvis, s * 0.212, 0.675, 0);
      const knee = group(hip, 0, -thighLength, 0);
      const ankle = group(knee, 0, -shinLength, 0);

      const cuff = new T.Mesh(new T.CapsuleGeometry(0.185, 0.07, 12, 24), mats.overall);
      cuff.position.set(0, -0.05, 0.002); cuff.castShadow = true; hip.add(cuff);
      const thigh = new T.Mesh(new T.CapsuleGeometry(0.122, 0.14, 14, 24), mats.skin);
      thigh.position.set(0, -0.14, 0); thigh.castShadow = true; hip.add(thigh);
      const shin = new T.Mesh(new T.CapsuleGeometry(0.118, 0.12, 14, 24), mats.skin);
      shin.position.set(0, -0.06, 0); shin.castShadow = true; knee.add(shin);
      const sock = new T.Mesh(new T.CylinderGeometry(0.132, 0.128, 0.12, 28), mats.sock);
      sock.position.set(0, -0.155, 0.004); knee.add(sock);
      const sockRim = new T.Mesh(new T.TorusGeometry(0.128, 0.02, 12, 28), mats.sock);
      sockRim.position.set(0, -0.10, 0.004); sockRim.rotation.x = Math.PI / 2; knee.add(sockRim);

      const sole = new T.Mesh(new T.CapsuleGeometry(0.13, 0.14, 12, 24), mats.shoeSole);
      sole.rotation.x = Math.PI / 2; sole.scale.set(1.24, 1.0, 0.40); sole.position.set(0, -0.055, 0.06); sole.castShadow = true; ankle.add(sole);
      const upper = new T.Mesh(new T.CapsuleGeometry(0.125, 0.13, 14, 24), mats.shoeUpper);
      upper.rotation.x = Math.PI / 2; upper.scale.set(1.18, 1.0, 0.68); upper.position.set(0, -0.005, 0.058); upper.castShadow = true; ankle.add(upper);
      const toe = new T.Mesh(sphereHi, mats.shoeToe);
      toe.position.set(0, -0.018, 0.154); toe.scale.set(0.138, 0.068, 0.106); ankle.add(toe);
      legs.push({ side: s, hip, knee, ankle });
    }
    return { root, pelvis, chest, body, head, sprout, eyelids, brows, mouthRig, tongue, arms, legs };
  }

  function buildPlatter(scene, mats) {
    const base = group(scene, 0, -0.035, 0);
    const section = [[0, 0.012], [0.83, 0.012], [1.24, 0.014], [1.56, 0.075], [1.66, 0.132], [1.666, 0.153], [1.648, 0.17], [1.55, 0.161], [1.32, 0.115], [0.95, 0.1], [0, 0.1]];
    const shape = new T.LatheGeometry(section.map(([x, y]) => new T.Vector2(x, y)), 100);
    const dish = new T.Mesh(shape, mats.dish);
    dish.scale.z = 0.81; dish.receiveShadow = true; base.add(dish);
    const rim = new T.Mesh(new T.TorusGeometry(1.652, 0.016, 14, 96), mats.dishRim);
    rim.rotation.x = Math.PI / 2; rim.scale.y = 0.81; rim.position.y = 0.156; base.add(rim);
    return base;
  }

  function buildShadow(scene) {
    const bitmap = document.createElement('canvas'); bitmap.width = bitmap.height = 128;
    const ctx = bitmap.getContext('2d'), g = ctx.createRadialGradient(64, 64, 0, 64, 64, 64);
    g.addColorStop(0, 'rgba(38, 42, 24, 0.36)'); g.addColorStop(0.45, 'rgba(38, 42, 24, 0.18)'); g.addColorStop(1, 'rgba(38, 42, 24, 0)');
    ctx.fillStyle = g; ctx.fillRect(0, 0, 128, 128);
    const m = new T.Mesh(new T.PlaneGeometry(1.63, 0.76), new T.MeshBasicMaterial({ map: new T.CanvasTexture(bitmap), transparent: true, depthWrite: false }));
    m.position.set(0, 0.075, 0.06); m.rotation.x = -Math.PI / 2; scene.add(m); return m;
  }

  // 自主在玉瓷盘上迈步走动、转身招手、开心连跳的完整步态周期
  const home = { x: -0.22, z: -0.06, yaw: 0.10 };
  const steps = [
    { at: 2.10, duration: 0.54, side: 1, x: -0.10, z: -0.015, yaw: 0.60, lift: 0.090 },
    { at: 2.67, duration: 0.60, side: -1, x: 0.03, z: 0.038, yaw: 0.80, lift: 0.124 },
    { at: 3.29, duration: 0.56, side: 1, x: 0.24, z: 0.095, yaw: 0.77, lift: 0.116 },
    { at: 3.89, duration: 0.54, side: -1, x: 0.25, z: 0.10, yaw: 0.71, lift: 0.090 },
    { at: 4.72, duration: 0.45, side: 1, x: 0.25, z: 0.10, yaw: 0.19, lift: 0.065 },
    { at: 5.23, duration: 0.45, side: -1, x: 0.25, z: 0.10, yaw: -0.16, lift: 0.065 },
    { at: 5.73, duration: 0.40, side: 1, x: 0.25, z: 0.10, yaw: -0.16, lift: 0.045 },
    { at: 10.60, duration: 0.54, side: -1, x: 0.12, z: 0.064, yaw: -0.72, lift: 0.090 },
    { at: 11.18, duration: 0.60, side: 1, x: -0.03, z: 0.01, yaw: -0.87, lift: 0.122 },
    { at: 11.81, duration: 0.56, side: -1, x: -0.22, z: -0.06, yaw: -0.82, lift: 0.113 },
    { at: 12.42, duration: 0.52, side: 1, x: -0.22, z: -0.06, yaw: -0.62, lift: 0.086 },
    { at: 13.20, duration: 0.49, side: -1, ...home, lift: 0.067 },
    { at: 13.73, duration: 0.45, side: 1, ...home, lift: 0.054 },
  ];

  function shoeMark(stance, side) {
    return { x: stance.x + side * 0.212 * Math.cos(stance.yaw), z: stance.z - side * 0.212 * Math.sin(stance.yaw), yaw: stance.yaw, lift: 0, toe: 0 };
  }
  function shoeAt(t, side) {
    let last = shoeMark(home, side);
    for (const step of steps) {
      if (step.at > t) break;
      if (step.side !== side) continue;
      const next = shoeMark(step, side), phase = (t - step.at) / step.duration;
      if (phase < 1) {
        const blend = ease(phase), arch = Math.pow(Math.sin(Math.PI * blend), 1.65);
        return {
          x: T.MathUtils.lerp(last.x, next.x, blend), z: T.MathUtils.lerp(last.z, next.z, blend),
          yaw: T.MathUtils.lerp(last.yaw, next.yaw, blend), lift: step.lift * arch,
          toe: 0.22 * Math.sin(TAU * blend) * arch,
        };
      }
      last = next;
    }
    return last;
  }
  function supportAt(t) {
    const p = ((t % cycle) + cycle) % cycle;
    const l = shoeAt(p, -1), r = shoeAt(p, 1);
    return { x: (l.x + r.x) / 2, z: (l.z + r.z) / 2, yaw: (l.yaw + r.yaw) / 2 };
  }
  function pulse(t, s, p, e) { return ease((t - s) / (p - s)) * (1 - ease((t - p) / (e - p))); }
  function jumpAt(t) {
    let height = 0, bend = 0, tuck = 0;
    for (const [start, duration, apex] of [[7.18, 0.47, 0.205], [8.09, 0.58, 0.265]]) {
      const u = clamp((t - start) / duration), land = start + duration;
      const smoothU = ease(u);
      height += 4 * smoothU * (1 - smoothU) * apex;
      tuck += Math.sin(Math.PI * smoothU) ** 2;
      bend += pulse(t, start - 0.42, start - 0.14, start) * 0.088;
      bend += pulse(t, land, land + 0.11, land + 0.45) * 0.105;
    }
    return { height, bend, tuck };
  }
  function greeting(t) {
    const phase = ((t + 1.04) % cycle + cycle) % cycle;
    return ease(phase / 0.72) * (1 - ease((phase - 1.72) / 0.86));
  }

  function animateCharacter(character, contact) {
    const { root, pelvis, chest, head, sprout, eyelids, brows, mouthRig, tongue, arms, legs } = character;
    const down = new T.Vector3(0, -1, 0), target = new T.Vector3(), axis = new T.Vector3();
    const bendDir = new T.Vector3(), upper = new T.Vector3(), lower = new T.Vector3();
    const q = new T.Quaternion(), footAngle = new T.Euler(0, 0, 0, 'YXZ');

    // 关节级阻尼平滑状态：让肩-肘-腕、头部、嫩芽与嘴巴呈现自然有机惯性
    let initialized = false;
    let hoverTarget = 0, hoverMix = 0;
    const st = {
      pelvisX: 0, pelvisZ: 0,
      chestX: 0, chestY: 0, chestZ: 0,
      headX: 0, headY: 0, headZ: 0,
      sproutX: 0, sproutZ: 0,
      mouthY: 0.92, mouthX: 1.0, mouthRot: -0.38,
      tongueY: -0.076, tongueSy: 0.030,
      browY: 0,
      arms: arms.map(() => ({ sx: -0.08, sy: 0, sz: 0.16, ex: -0.22, ez: 0.04, wx: -0.04, wy: 0, wz: 0 })),
    };

    function placeLeg(leg, shoe) {
      const { hip, knee, ankle, side } = leg;
      target.set(shoe.x, shoe.y, shoe.z);
      pelvis.worldToLocal(target).sub(hip.position);
      const reach = Math.min(target.length(), thighLength + shinLength - 0.00001);
      axis.copy(target).normalize();
      bendDir.set(side * 0.085, 0, 1);
      bendDir.addScaledVector(axis, -bendDir.dot(axis)).normalize();
      const along = (thighLength ** 2 + reach ** 2 - shinLength ** 2) / (2 * reach);
      upper.copy(axis).multiplyScalar(along).addScaledVector(bendDir, Math.sqrt(Math.max(0, thighLength ** 2 - along ** 2)));
      lower.copy(axis).multiplyScalar(reach).sub(upper).normalize();
      hip.quaternion.setFromUnitVectors(down, upper.normalize());
      lower.applyQuaternion(q.copy(hip.quaternion).invert());
      knee.quaternion.setFromUnitVectors(down, lower);
      knee.getWorldQuaternion(q);
      ankle.quaternion.setFromEuler(footAngle.set(shoe.toe, shoe.yaw, 0, 'YXZ')).premultiply(q.invert());
    }

    function pose(t, dt = 0) {
      const p = ((t % cycle) + cycle) % cycle, beat = TAU * p / cycle;
      const snap = !initialized || dt <= 0 || dt > 0.25;
      const stepDt = snap ? 1 : dt;
      const smooth = (cur, dst, speed) => (snap ? dst : damp(cur, dst, speed, stepDt));

      hoverMix = smooth(hoverMix, hoverTarget, 6.5);

      const shoes = [shoeAt(p, -1), shoeAt(p, 1)];
      const [left, right] = shoes;
      // 5 点平滑支撑中心，步态重心转移更柔和连贯
      const sM2 = supportAt(p - 0.28), sM1 = supportAt(p - 0.14), center = supportAt(p), sP1 = supportAt(p + 0.14), sP2 = supportAt(p + 0.28);
      const look = supportAt(p + 0.34);
      const yaw = (sM2.yaw + 2 * sM1.yaw + 3 * center.yaw + 2 * sP1.yaw + sP2.yaw) / 9;
      const weight = (left.lift - right.lift) / 0.125;
      const stride = (right.x - left.x) * Math.sin(yaw) + (right.z - left.z) * Math.cos(yaw);
      const jump = jumpAt(p), follow = jumpAt(p - 0.10);
      const breath = Math.sin(beat * 4.5);
      const greet = Math.min(1, greeting(p) + hoverMix * 0.42);
      const accent = greeting((p - 0.11 + cycle) % cycle);
      const sway = weight * 0.042 + 0.009 * Math.sin(beat * 2);

      root.position.set(
        (sM2.x + 2 * sM1.x + 3 * center.x + 2 * sP1.x + sP2.x) / 9 + Math.cos(yaw) * sway,
        -0.057 + jump.height - jump.bend + 0.012 * Math.abs(weight) + 0.004 * breath,
        (sM2.z + 2 * sM1.z + 3 * center.z + 2 * sP1.z + sP2.z) / 9 - Math.sin(yaw) * sway
      );
      root.rotation.y = yaw;

      st.pelvisX = smooth(st.pelvisX, 0.030 * jump.bend / 0.11, 11);
      st.pelvisZ = smooth(st.pelvisZ, -0.042 * weight + 0.012 * Math.sin(beat * 2), 10);
      pelvis.rotation.set(st.pelvisX, 0, st.pelvisZ);

      st.chestX = smooth(st.chestX, 0.48 * jump.bend - 0.045 * jump.tuck + 0.011 * breath, 10.5);
      st.chestY = smooth(st.chestY, -0.22 * stride + 0.20 * (look.yaw - yaw) + 0.03 * Math.sin(beat * 2), 9.5);
      st.chestZ = smooth(st.chestZ, 0.026 * weight - 0.026 * greet + 0.010 * Math.sin(beat * 2 + 0.4), 9.5);
      chest.rotation.set(st.chestX, st.chestY, st.chestZ);

      st.headX = smooth(st.headX, 0.026 * breath + 0.44 * follow.bend - 0.068 * follow.tuck - 0.04 * hoverMix, 8.8);
      st.headY = smooth(st.headY, (look.yaw - yaw) * 0.78 - 0.12 * Math.sin(beat * 2) + 0.11 * greet, 8.5);
      st.headZ = smooth(st.headZ, 0.044 * Math.sin(beat * 2 + 0.35) - 0.082 * accent - 0.055 * hoverMix + 0.020 * weight, 8.2);
      head.rotation.set(st.headX, st.headY, st.headZ);

      st.sproutX = smooth(st.sproutX, 0.12 * (jump.tuck - follow.tuck) + 0.024 * breath, 6.8);
      st.sproutZ = smooth(st.sproutZ, -0.062 * Math.sin(beat * 2 - 0.28) + 0.115 * (greet - accent) + 0.068 * weight + 0.04 * hoverMix, 6.5);
      sprout.rotation.set(st.sproutX, 0, st.sproutZ);

      // 肩-肘-腕三级平滑跟随：挥手更柔和优雅、待机与迈步自然摆动不僵硬
      arms.forEach(({ side, shoulder, elbow, wrist }, idx) => {
        const a = st.arms[idx];
        const wave = side === 1 ? greet : 0;
        const idleSwing = Math.sin(beat * 2 + (side === 1 ? 0 : Math.PI)) * 0.055;
        const waveArc = Math.sin(beat * 14 + 0.2);
        const wristFlick = Math.sin(beat * 14 - 0.55);

        const tsx = side * 0.86 * stride + idleSwing - 0.08 - 0.22 * jump.tuck + 0.88 * jump.bend - 0.14 * wave;
        const tsy = side * (0.045 + 0.05 * wave);
        const tsz = side * (0.165 + 0.048 * breath + 0.90 * wave + 0.44 * jump.tuck + 0.022 * Math.abs(stride));

        const tex = -0.22 - 0.18 * wave - 0.12 * jump.tuck - side * 0.24 * stride + 0.04 * Math.sin(beat * 2 - 0.35);
        const tez = side * (0.05 + wave * (0.94 + 0.16 * waveArc));

        const twx = -0.03 - 0.11 * wave + 0.035 * Math.sin(beat * 2 - 0.65);
        const twy = 0.10 * side * wave;
        const twz = side * (0.02 * breath + wave * (0.14 + 0.26 * wristFlick));

        a.sx = smooth(a.sx, tsx, 10.5); a.sy = smooth(a.sy, tsy, 10.5); a.sz = smooth(a.sz, tsz, 10.0);
        a.ex = smooth(a.ex, tex, 9.0);  a.ez = smooth(a.ez, tez, 8.8);
        a.wx = smooth(a.wx, twx, 7.8);  a.wy = smooth(a.wy, twy, 7.8);  a.wz = smooth(a.wz, twz, 7.6);

        shoulder.rotation.set(a.sx, a.sy, a.sz);
        elbow.rotation.set(a.ex, 0, a.ez);
        wrist.rotation.set(a.wx, a.wy, a.wz);
      });

      // 灵动眨眼（自然双节奏）
      const blink1 = Math.pow(Math.max(0, Math.cos(beat * 4 + 2.2)), 110);
      const blink2 = Math.pow(Math.max(0, Math.cos(beat * 4 + 4.9)), 140);
      const blink = 1 - 0.92 * Math.max(blink1, blink2);
      for (const eye of eyelids) eye.scale.y = 1.12 * blink;

      // 嘴巴与舌头灵动动画：挥手时亲切打招呼说话、跳跃时开心大笑、平时伴随轻柔哼唱与微笑呼吸
      const chatterEnv = Math.pow(0.5 + 0.5 * Math.sin(beat * 3 - 0.3), 1.8);
      const syllable = 0.5 + 0.5 * Math.sin(p * 8.4) * (0.68 + 0.32 * Math.cos(p * 4.7));
      const greetTalk = greet * (0.35 + 0.65 * (0.5 + 0.5 * Math.sin(p * 10.6 + 0.4)));
      const idleTalk = chatterEnv * 0.48 * syllable;
      const jumpJoy = clamp(jump.height * 4.8 + jump.tuck * 0.45);
      const openAmt = clamp(0.18 + 0.08 * breath + Math.max(greetTalk * 0.78, idleTalk, jumpJoy * 0.85, hoverMix * 0.52), 0.12, 1.0);

      const targetMouthY = 0.46 + openAmt * 0.82;
      const targetMouthX = 0.94 + openAmt * 0.15 + greet * 0.05 + jumpJoy * 0.06;
      const targetMouthRot = -0.36 - openAmt * 0.08;
      const targetTongueY = -0.082 + openAmt * 0.012;
      const targetTongueSy = 0.016 + openAmt * 0.020;
      const targetBrowY = (greet * 0.014 + jumpJoy * 0.018 + hoverMix * 0.010);

      st.mouthY = smooth(st.mouthY, targetMouthY, 15.0);
      st.mouthX = smooth(st.mouthX, targetMouthX, 13.5);
      st.mouthRot = smooth(st.mouthRot, targetMouthRot, 14.0);
      st.tongueY = smooth(st.tongueY, targetTongueY, 15.0);
      st.tongueSy = smooth(st.tongueSy, targetTongueSy, 15.0);
      st.browY = smooth(st.browY, targetBrowY, 10.0);

      mouthRig.scale.set(st.mouthX, st.mouthY, 1);
      mouthRig.rotation.x = st.mouthRot;
      tongue.position.y = st.tongueY;
      tongue.scale.set(0.072 + openAmt * 0.008, st.tongueSy, 0.012);
      for (const brow of brows) brow.position.y = st.browY;

      root.updateMatrixWorld(true);
      let lowerBy = 0;
      legs.forEach(({ hip }, i) => {
        const shoe = shoes[i];
        shoe.y = 0.169 + jump.height + 0.083 * jump.tuck + shoe.lift;
        shoe.toe += 0.21 * jump.tuck;
        hip.getWorldPosition(target);
        const horizontal = (shoe.x - target.x) ** 2 + (shoe.z - target.z) ** 2;
        const maxRise = Math.sqrt(Math.max(0, (thighLength + shinLength - 0.002) ** 2 - horizontal));
        lowerBy = Math.max(lowerBy, target.y - shoe.y - maxRise);
      });
      root.position.y -= lowerBy;
      root.updateMatrixWorld(true);
      legs.forEach((leg, i) => placeLeg(leg, shoes[i]));
      contact.position.set(root.position.x, 0.075, root.position.z + 0.06);
      contact.material.opacity = 1 - jump.height * 1.7;
      contact.scale.setScalar(1 + jump.height * 0.4);
      initialized = true;
    }

    pose.setHover = (active) => { hoverTarget = active ? 1 : 0; };
    return pose;
  }

  function mount(canvas) {
    const renderer = new T.WebGLRenderer({ canvas, alpha: true, antialias: true, powerPreference: 'high-performance' });
    renderer.setClearColor(0xffffff, 0);
    renderer.setPixelRatio(Math.min(devicePixelRatio || 1, 2));
    renderer.outputColorSpace = T.SRGBColorSpace;
    renderer.toneMapping = T.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 0.88;
    renderer.shadowMap.enabled = true;
    renderer.shadowMap.type = T.PCFSoftShadowMap;

    const scene = new T.Scene();
    scene.environment = createStudioEnv(renderer);

    const camera = new T.PerspectiveCamera(28, 1.4, 0.1, 40);
    scene.add(new T.HemisphereLight('#fffaf0', '#c2ab96', 0.65));
    const key = new T.DirectionalLight('#fff2df', 1.25);
    key.position.set(-3.2, 6.2, 5.2);
    key.castShadow = true;
    key.shadow.mapSize.set(1024, 1024);
    Object.assign(key.shadow.camera, { left: -3, right: 3, top: 4, bottom: -3, near: 0.1, far: 15 });
    key.shadow.normalBias = 0.015; key.shadow.bias = -0.0004; key.shadow.radius = 5;
    scene.add(key);

    const rim = new T.DirectionalLight('#d8ffe8', 0.9);
    rim.position.set(3.4, 4.2, -3.5);
    scene.add(rim);

    const mats = makeMats();
    const character = buildCharacter(scene, mats);
    const contact = buildShadow(scene);
    buildPlatter(scene, mats);
    const pose = animateCharacter(character, contact);

    function resize() {
      const w = canvas.clientWidth || 460, h = canvas.clientHeight || 310;
      renderer.setSize(w, h, false);
      camera.aspect = w / h;
      camera.position.set(0.06, 3.25, 8.2);
      camera.lookAt(0, 1.54, 0);
      camera.updateProjectionMatrix();
    }
    resize();
    pose(0);
    renderer.render(scene, camera);

    const media = matchMedia('(prefers-reduced-motion: reduce)');
    let visible = true, frame = 0, previous = 0, elapsed = 0;

    function animate(now) {
      frame = 0;
      if (!visible || document.hidden || media.matches) return;
      const delta = Math.max(0, Math.min(80, now - previous));
      previous = now;
      const dt = delta / 1000;
      elapsed += dt;
      pose(elapsed, dt);
      renderer.render(scene, camera);
      frame = requestAnimationFrame(animate);
    }
    const hoverHost = canvas.closest('.mascot-scene') || canvas;
    hoverHost.addEventListener('pointerenter', () => pose.setHover(true));
    hoverHost.addEventListener('pointerleave', () => pose.setHover(false));
    function schedule() {
      cancelAnimationFrame(frame);
      previous = performance.now();
      if (media.matches) { pose(0); renderer.render(scene, camera); }
      else if (visible && !document.hidden) frame = requestAnimationFrame(animate);
    }
    new ResizeObserver(() => { resize(); pose(media.matches ? 0 : elapsed); renderer.render(scene, camera); }).observe(canvas);
    new IntersectionObserver(([e]) => { visible = e.isIntersecting; schedule(); }).observe(canvas);
    media.addEventListener('change', schedule);
    document.addEventListener('visibilitychange', schedule);
    canvas.classList.add('ready');
    schedule();
  }

  const canvas = document.getElementById('shanbao-stage');
  if (canvas) {
    try { mount(canvas); } catch (e) { console.info('Fallback to static Shanbao poster.', e.message); }
  }
})();
