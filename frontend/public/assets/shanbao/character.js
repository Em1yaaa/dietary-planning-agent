/* Articulated kitchen mascot. Body and portrait use the same clay model. */
(() => {
  const T = window.THREE;
  if (!T) return;
  const circle = Math.PI * 2;
  const clamp = (v) => Math.max(0, Math.min(1, v));
  const ease = (v) => { const x = clamp(v); return x * x * (3 - 2 * x); };
  const sphere = new T.SphereGeometry(1, 40, 28);
  const materials = new Map();
  function clay(color, glossy = false) {
    const key = color + glossy;
    if (!materials.has(key)) materials.set(key, new T.MeshStandardMaterial({
      color, roughness: glossy ? .24 : .62, metalness: 0
    }));
    return materials.get(key);
  }
  function group(parent, x=0, y=0, z=0) {
    const g = new T.Group(); g.position.set(x,y,z); parent.add(g); return g;
  }
  function mesh(parent, shape, mat, x=0, y=0, z=0) {
    const m = new T.Mesh(shape, mat); m.position.set(x,y,z);
    m.castShadow = true; parent.add(m); return m;
  }
  function oval(parent, center, radii, color, gloss=false) {
    const m = mesh(parent, sphere, clay(color, gloss), ...center); m.scale.set(...radii); return m;
  }
  function line(parent, points, radius, color) {
    const path = new T.CatmullRomCurve3(points.map(p => new T.Vector3(...p)));
    return mesh(parent, new T.TubeGeometry(path, 22, radius, 8, false), clay(color));
  }
  function leaf(parent, origin, width, length, tilt, color, twist=0) {
    const g = group(parent,...origin); g.rotation.z=tilt; g.rotation.y=twist;
    const pos=[], ix=[], n=22, sections=20;
    for(let i=0;i<=n;i++) {
      const t=i/n, swell=Math.pow(Math.max(.0001,Math.sin(Math.PI*t)),.8);
      for(let j=0;j<=sections;j++) {
        const a=j/sections*circle;
        pos.push(width*swell*Math.cos(a),length*t, .12*t*t+width*.32*swell*Math.sin(a));
        if(i<n && j<sections){const k=i*(sections+1)+j;ix.push(k,k+sections+1,k+1,k+1,k+sections+1,k+sections+2);}
      }
    }
    const geom=new T.BufferGeometry();
    geom.setAttribute('position',new T.Float32BufferAttribute(pos,3));geom.setIndex(ix);geom.computeVertexNormals();
    const m=mesh(g,geom,clay(color)); m.material.side=T.DoubleSide;
    line(g,[[0,.07,.025],[0,length*.4,width*.33+.02],[0,length*.69,width*.29+.06],[0,length*.9,.115]],.008,'#a2c369');
    return g;
  }
  // Blend the soft vegetable curls into one sculpt instead of intersecting hard shells.
  function sproutHair() {
    const locks = [
      [0,.37,-.12,1.005,.727,.74,0],[-.81,.22,-.06,.26,.40,.41,-.24],
      [.80,.21,-.07,.27,.40,.41,.2],[-.64,.32,.33,.39,.43,.37,-.30],
      [.64,.31,.32,.39,.44,.37,.33],[-.41,.55,.37,.39,.37,.32,-.36],
      [.28,.60,.35,.45,.36,.34,.26],[-.055,.42,.48,.49,.405,.38,-.17]
    ].map(([x,y,z,w,h,d,r])=>({x,y,z,w,h,d,c:Math.cos(r),s:Math.sin(r),scale:Math.min(w,h,d)}));
    function surface(x,y,z) {
      let nearest=10;
      for(const lock of locks) {
        const dx=x-lock.x,dy=y-lock.y,dz=z-lock.z;
        const u=(dx*lock.c+dy*lock.s)/lock.w, v=(dy*lock.c-dx*lock.s)/lock.h;
        const dist=(Math.sqrt(u*u+v*v+dz*dz/(lock.d*lock.d))-1)*lock.scale;
        const blend=Math.max(0,.105-Math.abs(nearest-dist));
        nearest=Math.min(nearest,dist)-blend*blend/(4*.105);
      }
      return nearest;
    }
    const geo=new T.SphereGeometry(1,112,76), p=geo.attributes.position, normals=geo.attributes.normal;
    const colors=[], shade=new T.Color('#79a751'),light=new T.Color('#9abc6b'), temp=new T.Color();
    for(let i=0;i<p.count;i++){
      const dx=p.getX(i),dy=p.getY(i),dz=p.getZ(i);
      let low=0,high=1.8;
      for(let j=0;j<15;j++){
        const mid=(low+high)/2;
        if(surface(dx*mid,.40+dy*mid,-.06+dz*mid)<0)low=mid;else high=mid;
      }
      const x=dx*low,y=.40+dy*low,z=-.06+dz*low,e=.001;
      p.setXYZ(i,x,y,z);
      const n=new T.Vector3(surface(x+e,y,z)-surface(x-e,y,z),surface(x,y+e,z)-surface(x,y-e,z),surface(x,y,z+e)-surface(x,y,z-e)).normalize();
      normals.setXYZ(i,n.x,n.y,n.z);
      temp.copy(shade).lerp(light,clamp(.38+y*.53));colors.push(temp.r,temp.g,temp.b);
    }
    geo.setAttribute('color',new T.Float32BufferAttribute(colors,3));
    return geo;
  }
  function blush(parent,side) {
    const c=document.createElement('canvas');c.width=c.height=64;const ctx=c.getContext('2d');
    const gradient=ctx.createRadialGradient(32,32,1,32,32,31);
    gradient.addColorStop(0,'rgba(244,130,114,.72)');gradient.addColorStop(.52,'rgba(244,140,119,.49)');gradient.addColorStop(1,'rgba(244,140,119,0)');
    ctx.fillStyle=gradient;ctx.fillRect(0,0,64,64);
    const tex=new T.CanvasTexture(c);tex.colorSpace=T.SRGBColorSpace;
    const geo=new T.PlaneGeometry(.32,.15,10,6),pos=geo.attributes.position;
    for(let i=0;i<pos.count;i++){
      const x=side*.49+pos.getX(i),y=-.28+pos.getY(i);
      const z=.08+.65*Math.sqrt(Math.max(0,1-(x/.795)**2-((y+.012)/.679)**2));
      pos.setXYZ(i,x,y,z+.004);
    }
    const cheek=mesh(parent,geo,new T.MeshBasicMaterial({map:tex,transparent:true,depthWrite:false}));
    cheek.castShadow=false;
  }
  function buildCharacter(scene) {
    const root=group(scene), pelvis=group(root), chest=group(pelvis,0,.94,0);
    const body=group(chest,0,-.94,0), head=group(body,0,2.11,.02);
    const skin='#ffcfac', cream='#fff2d7', jade='#378e60', green='#448c52';
    // A continuous cap gives the curls a smooth silhouette from the back.
    oval(head,[0,-.012,.08],[.795,.679,.65],skin);
    for(const s of [-1,1]) {
      oval(head,[s*.779,-.12,.08],[.135,.16,.14],skin);
      oval(head,[s*.827,-.13,.177],[.066,.081,.035],'#f2ac91');
    }
    mesh(head,sproutHair(),new T.MeshStandardMaterial({vertexColors:true,roughness:.44}));
    const sprout=group(head,0,1.028,-.02);
    oval(sprout,[0,.044,0],[.049,.094,.046],green);
    leaf(sprout,[.005,.045,.002],.122,.37,-.74,'#79aa44',-.18);
    leaf(sprout,[-.006,.039,-.004],.158,.45,.72,'#86b54d',.22);
    const eyelids=[];
    for(const s of [-1,1]) {
      const eye=group(head,s*.30,-.135,.663);eye.rotation.y=s*.33;eye.scale.x=1.13;eyelids.push(eye);
      oval(eye,[0,0,0],[.132,.161,.052],'#fff5de');
      oval(eye,[0,.004,.02],[.114,.151,.052],'#593328',true);
      oval(eye,[0,.029,.052],[.083,.099,.035],'#382320',true);
      oval(eye,[-.040,.078,.081],[.036,.042,.010],'#fffdf4');
      oval(eye,[.044,-.052,.071],[.014,.014,.007],'#ffe6bc');
      blush(head,s);
      for(let i=0;i<2;i++) {
        const freckle=oval(head,[s*(.475+i*.05),-.273,.580-i*.03],[.011,.022,.008],'#ffe0cb');
        freckle.rotation.z=-.45;
      }
    }
    oval(head,[0,-.228,.683],[.040,.031,.024],'#ffd0ad');
    const smile=new T.Shape();
    smile.moveTo(-.13,.032); smile.bezierCurveTo(-.098,.047,-.052,.013,0,.017);
    smile.bezierCurveTo(.061,.015,.106,.046,.132,.031);
    smile.bezierCurveTo(.132,-.088,.075,-.124,0,-.12);
    smile.bezierCurveTo(-.071,-.121,-.129,-.073,-.13,.032);
    const mouth=mesh(head,new T.ExtrudeGeometry(smile,{depth:.012,bevelThickness:.009,bevelSize:.008,bevelSegments:3}),clay('#774132'),0,-.35,.637);
    mouth.rotation.x=-.43;
    oval(mouth,[.006,-.083,.026],[.075,.028,.006],'#ec927d');
    // Short chef's jacket, bib overalls, stitched pocket and a fried-egg pin.
    oval(body,[0,1.16,-.008],[.47,.47,.34],cream);
    oval(pelvis,[0,.835,.004],[.476,.343,.344],jade);
    oval(body,[0,1.00,.237],[.363,.295,.133],jade);
    oval(body,[0,1.03,.355],[.177,.115,.026],'#2b7850');
    line(body,[[-.136,1.075,.375],[0,1.062,.394],[.137,1.075,.373]],.009,'#b1c79a');
    const pocketLeaf=oval(body,[.015,1.018,.385],[.054,.023,.008],'#bbd59e');pocketLeaf.rotation.z=.45;
    for(const s of [-1,1]) {
      const strap=oval(body,[s*.259,1.27,.216],[.066,.227,.067],jade);
      strap.rotation.z=-s*.28;strap.rotation.x=-.45;
      oval(body,[s*.22,1.185,.319],[.044,.044,.024],'#e7ad47',true);
    }
    const pin=group(body,-.228,1.265,.308);
    for(let k=0;k<5;k++)oval(pin,[Math.sin(k*circle/5)*.039,Math.cos(k*circle/5)*.039,0],[.045,.046,.024],'#fff8db');
    oval(pin,[0,0,.024],[.041,.041,.020],'#efad35');
    const arms=[],legs=[];
    for(const s of [-1,1]) {
      const shoulder=group(body,s*.377,1.325,0);
      const elbow=group(shoulder,s*.072,-.20,0);
      const wrist=group(elbow,s*.025,-.155,.012);
      oval(shoulder,[s*.055,-.095,0],[.166,.167,.177],cream);
      oval(elbow,[0,-.060,0],[.104,.142,.110],skin);
      oval(wrist,[s*.005,-.040,.008],[.113,.109,.115],skin);
      oval(wrist,[-s*.054,-.028,.081],[.051,.063,.052],skin);
      arms.push({side:s,shoulder,elbow,wrist});
      const hip=group(pelvis,s*.212,.675,0), knee=group(hip,0,-thighLength,0);
      const ankle=group(knee,0,-shinLength,0);
      oval(hip,[0,-.053,.002],[.228,.171,.254],jade);
      oval(hip,[0,-.164,0],[.138,.136,.143],skin);
      oval(knee,[0,-.042,.002],[.132,.108,.143],skin);
      oval(knee,[0,-.147,.005],[.145,.107,.151],cream);
      oval(ankle,[0,-.060,.060],[.203,.044,.245],'#70533f');
      oval(ankle,[0,-.010,.059],[.202,.096,.246],'#8a6a50');
      oval(ankle,[0,-.019,.152],[.173,.068,.162],'#f3e8cd');
      legs.push({side:s,hip,knee,ankle});
    }
    return {root,pelvis,chest,body,head,sprout,eyelids,arms,legs};
  }
  function buildPlatter(scene) {
    const base=group(scene,0,-.035,0);
    const section=[[0,.012],[.83,.012],[1.24,.014],[1.56,.075],[1.66,.132],[1.666,.153],[1.648,.17],[1.55,.161],[1.32,.115],[.95,.1],[0,.1]];
    const shape=new T.LatheGeometry(section.map(([x,y])=>new T.Vector2(x,y)),100);
    const dish=mesh(base,shape,clay('#c9dec9',true));dish.scale.z=.81;dish.receiveShadow=true;
    const rim=mesh(base,new T.TorusGeometry(1.650,.011,10,96),clay('#90ab87'),0,.155,0);
    rim.rotation.x=Math.PI/2;rim.scale.y=.81;
    return base;
  }
  function shadow(scene) {
    const bitmap=document.createElement('canvas'); bitmap.width=bitmap.height=128;
    const ctx=bitmap.getContext('2d'), g=ctx.createRadialGradient(64,64,0,64,64,64);
    g.addColorStop(0,'rgba(68,66,32,.38)');g.addColorStop(.42,'rgba(68,66,32,.22)');g.addColorStop(1,'rgba(68,66,32,0)');
    ctx.fillStyle=g;ctx.fillRect(0,0,128,128);
    const m=mesh(scene,new T.PlaneGeometry(1.63,.76),new T.MeshBasicMaterial({map:new T.CanvasTexture(bitmap),transparent:true,depthWrite:false}),0,.075,.06);
    m.rotation.x=-Math.PI/2;m.castShadow=false;return m;
  }
  const thighLength=.245, shinLength=.23, cycle=18;
  const home={x:-.22,z:-.06,yaw:.10};
  // A step moves just one shoe. The other shoe keeps its mark on the plate,
  // including the small pivot steps when Shanbao turns to face the family.
  const steps=[
    {at:2.10, duration:.54, side: 1, x:-.10,z:-.015,yaw:.60, lift:.090},
    {at:2.67, duration:.60, side:-1, x: .03,z: .038,yaw:.80, lift:.124},
    {at:3.29, duration:.56, side: 1, x: .24,z: .095,yaw:.77, lift:.116},
    {at:3.89, duration:.54, side:-1, x: .25,z: .10, yaw:.71, lift:.090},
    {at:4.72, duration:.45, side: 1, x: .25,z: .10, yaw:.19, lift:.065},
    {at:5.23, duration:.45, side:-1, x: .25,z: .10, yaw:-.16,lift:.065},
    {at:5.73, duration:.40, side: 1, x: .25,z: .10, yaw:-.16,lift:.045},
    {at:10.60,duration:.54, side:-1, x: .12,z: .064,yaw:-.72,lift:.090},
    {at:11.18,duration:.60, side: 1, x:-.03,z: .01, yaw:-.87,lift:.122},
    {at:11.81,duration:.56, side:-1, x:-.22,z:-.06, yaw:-.82,lift:.113},
    {at:12.42,duration:.52, side: 1, x:-.22,z:-.06, yaw:-.62,lift:.086},
    {at:13.20,duration:.49, side:-1, ...home, lift:.067},
    {at:13.73,duration:.45, side: 1, ...home, lift:.054}
  ];
  function shoeMark(stance,side) {
    return {x:stance.x+side*.212*Math.cos(stance.yaw),z:stance.z-side*.212*Math.sin(stance.yaw),
      yaw:stance.yaw,lift:0,toe:0};
  }
  function shoeAt(t,side) {
    let last=shoeMark(home,side);
    for(const step of steps){
      if(step.at>t)break;
      if(step.side!==side)continue;
      const next=shoeMark(step,side), phase=(t-step.at)/step.duration;
      if(phase<1){
        const blend=ease(phase), arch=Math.sin(Math.PI*phase)**2;
        return {x:T.MathUtils.lerp(last.x,next.x,blend),z:T.MathUtils.lerp(last.z,next.z,blend),
          yaw:T.MathUtils.lerp(last.yaw,next.yaw,blend),lift:step.lift*arch,
          toe:.25*Math.sin(circle*phase)*arch};
      }
      last=next;
    }
    return last;
  }
  function supportAt(t) {
    const left=shoeAt(t,-1),right=shoeAt(t,1);
    return {x:(left.x+right.x)/2,z:(left.z+right.z)/2,yaw:(left.yaw+right.yaw)/2};
  }
  function pulse(t,start,peak,end) {
    return ease((t-start)/(peak-start))*(1-ease((t-peak)/(end-peak)));
  }
  function jumpAt(t) {
    let height=0,bend=0,tuck=0;
    for(const [start,duration,apex] of [[7.18,.47,.205],[8.09,.58,.265]]){
      const u=clamp((t-start)/duration),land=start+duration;
      height+=4*u*(1-u)*apex;
      tuck+=Math.sin(Math.PI*u)**2;
      bend+=pulse(t,start-.40,start-.13,start)*.092;
      bend+=pulse(t,land,land+.10,land+.43)*.11;
    }
    return {height,bend,tuck};
  }
  function greeting(t) {
    const phase=(t+1.04)%cycle;
    return ease(phase/.65)*(1-ease((phase-1.77)/.77));
  }
  function animateCharacter(character,contact) {
    const {root,pelvis,chest,head,sprout,eyelids,arms,legs}=character;
    const down=new T.Vector3(0,-1,0),target=new T.Vector3(),axis=new T.Vector3();
    const bendDir=new T.Vector3(),upper=new T.Vector3(),lower=new T.Vector3();
    const q=new T.Quaternion(),footAngle=new T.Euler(0,0,0,'YXZ');
    function placeLeg(leg,shoe) {
      const {hip,knee,ankle,side}=leg;
      target.set(shoe.x,shoe.y,shoe.z);
      pelvis.worldToLocal(target).sub(hip.position);
      const reach=Math.min(target.length(),thighLength+shinLength-.00001);
      axis.copy(target).normalize();
      // Solve hip and knee analytically, with knees tracking forward over the toes.
      bendDir.set(side*.085,0,1);
      bendDir.addScaledVector(axis,-bendDir.dot(axis)).normalize();
      const along=(thighLength**2+reach**2-shinLength**2)/(2*reach);
      upper.copy(axis).multiplyScalar(along).addScaledVector(bendDir,Math.sqrt(Math.max(0,thighLength**2-along**2)));
      lower.copy(axis).multiplyScalar(reach).sub(upper).normalize();
      hip.quaternion.setFromUnitVectors(down,upper.normalize());
      lower.applyQuaternion(q.copy(hip.quaternion).invert());
      knee.quaternion.setFromUnitVectors(down,lower);
      knee.getWorldQuaternion(q);
      ankle.quaternion.setFromEuler(footAngle.set(shoe.toe,shoe.yaw,0,'YXZ')).premultiply(q.invert());
    }
    return function pose(t) {
      const p=t%cycle, beat=circle*p/cycle;
      const shoes=[shoeAt(p,-1),shoeAt(p,1)];
      const [left,right]=shoes, center=supportAt(p);
      const before=supportAt(p-.20),after=supportAt(p+.20),look=supportAt(p+.32);
      const yaw=(before.yaw+2*center.yaw+after.yaw)/4;
      const weight=(left.lift-right.lift)/.125;
      const stride=(right.x-left.x)*Math.sin(yaw)+(right.z-left.z)*Math.cos(yaw);
      const jump=jumpAt(p), follow=jumpAt(p-.09), breath=Math.sin(beat*5);
      const greet=greeting(p),accent=greeting((p-.09+cycle)%cycle);
      const sway=weight*.045+.008*Math.sin(beat*2);
      root.position.set((before.x+2*center.x+after.x)/4+Math.cos(yaw)*sway,
        -.057+jump.height-jump.bend+.013*Math.abs(weight),
        (before.z+2*center.z+after.z)/4-Math.sin(yaw)*sway);
      root.rotation.y=yaw;
      pelvis.rotation.set(.032*jump.bend/.11,0,-.044*weight);
      chest.rotation.set(.52*jump.bend-.045*jump.tuck+.008*breath,
        -.20*stride+.18*(look.yaw-yaw),.024*weight-.020*greet);
      head.rotation.set(.022*breath+.48*follow.bend-.065*follow.tuck,
        (look.yaw-yaw)*.75-.11*Math.sin(beat*2)+.10*greet,
        .037*Math.sin(beat*2+.3)-.075*accent+.018*weight);
      sprout.rotation.set(.10*(jump.tuck-follow.tuck),0,
        -.047*Math.sin(beat*2-.22)+.095*(greet-accent)+.055*weight);
      for(const {side,shoulder,elbow,wrist} of arms) {
        const wave=side===1?greet:0, ripple=Math.sin(beat*21+.4);
        shoulder.rotation.set(side*.82*stride-.09-.20*jump.tuck+.92*jump.bend,
          side*.04,side*(.17+.045*breath+.88*wave+.43*jump.tuck));
        elbow.rotation.set(-.24-.16*wave-.10*jump.tuck-side*.20*stride,
          0,side*(.045+wave*(.96+.14*ripple)));
        wrist.rotation.set(-.04-.10*wave, .09*side*wave,
          side*wave*(.14+.28*Math.sin(beat*21-.4)));
      }
      const blink=1-.92*Math.pow(Math.max(0,Math.cos(beat*4+2.2)),115);
      for(const eye of eyelids)eye.scale.y=1.16*blink;
      // First lower the pelvis if a planted shoe is at the limit of its reach.
      // Then solve both legs against their world-space marks.
      root.updateMatrixWorld(true);
      let lowerBy=0;
      legs.forEach(({hip},i)=>{
        const shoe=shoes[i];
        shoe.y=.169+jump.height+.083*jump.tuck+shoe.lift;
        shoe.toe+=.21*jump.tuck;
        hip.getWorldPosition(target);
        const horizontal=(shoe.x-target.x)**2+(shoe.z-target.z)**2;
        const maxRise=Math.sqrt(Math.max(0,(thighLength+shinLength-.002)**2-horizontal));
        lowerBy=Math.max(lowerBy,target.y-shoe.y-maxRise);
      });
      root.position.y-=lowerBy;
      root.updateMatrixWorld(true);
      legs.forEach((leg,i)=>placeLeg(leg,shoes[i]));
      contact.position.set(root.position.x,.075,root.position.z+.06);
      contact.material.opacity=1-jump.height*1.7;
      contact.scale.setScalar(1+jump.height*.4);
    };
  }
  function mount(canvas,{portrait=false,still=false}={}) {
    const renderer=new T.WebGLRenderer({canvas,alpha:true,antialias:true,preserveDrawingBuffer:still,powerPreference:'low-power'});
    renderer.setClearColor(0xffffff,0);
    renderer.setPixelRatio(Math.min(devicePixelRatio,2));
    renderer.outputColorSpace=T.SRGBColorSpace;
    renderer.shadowMap.enabled=true;renderer.shadowMap.type=T.PCFSoftShadowMap;
    const scene=new T.Scene(), camera=new T.OrthographicCamera(-2,2,2,-2,.1,30);
    scene.add(new T.AmbientLight('#fff8ed',.7));
    scene.add(new T.HemisphereLight('#fff8ed','#f0d8c6',1.34));
    const key=new T.DirectionalLight('#fff7e9',1.6);key.position.set(-3,6,5);key.castShadow=true;
    key.shadow.mapSize.set(1024,1024);Object.assign(key.shadow.camera,{left:-3,right:3,top:4,bottom:-3,near:.1,far:15});
    key.shadow.normalBias=.015;key.shadow.bias=-.0004;key.shadow.radius=5;scene.add(key);
    const rim=new T.DirectionalLight('#f5ffe8',1.30);rim.position.set(3,4,-3);scene.add(rim);
    const character=buildCharacter(scene);
    const contact=shadow(scene);
    const platter=buildPlatter(scene);
    const pose=animateCharacter(character,contact);
    if(portrait){
      platter.visible=false;contact.visible=false;
      for(const child of character.pelvis.children)child.visible=child===character.chest;
      for(const child of character.body.children)child.visible=child===character.head;
      character.root.rotation.y=.02;character.head.rotation.z=-.03;
    }
    function resize() {
      const w=canvas.clientWidth||440,h=canvas.clientHeight||300;
      renderer.setSize(w,h,false);
      const span=portrait?2.19:4.04, aspect=w/h;
      camera.left=-span*aspect/2;camera.right=-camera.left;camera.top=span/2;camera.bottom=-camera.top;
      const focus=portrait?2.44:1.83;
      camera.position.set(.08,focus+(portrait?.72:1.54),8);camera.lookAt(0,focus,0);camera.updateProjectionMatrix();
    }
    function draw(t=0) {
      if(!portrait)pose(t);
      renderer.render(scene,camera);
    }
    resize();draw();
    if(still)return {draw,dispose:()=>renderer.dispose()};
    const media=matchMedia('(prefers-reduced-motion: reduce)');
    const frameInterval=1000/30;
    let visible=true, contextLost=false, frame=0, previous=0, pending=0, elapsed=0;
    function animate(now) {
      frame=0;
      if(contextLost||!visible||document.hidden||media.matches)return;
      const delta=Math.max(0,Math.min(120,now-previous));
      previous=now;pending+=delta;elapsed+=delta/1000;
      if(pending>=frameInterval-.1){
        draw(elapsed);pending=Math.max(0,pending-frameInterval*Math.max(1,Math.floor(pending/frameInterval)));
      }
      frame=requestAnimationFrame(animate);
    }
    function schedule(){
      cancelAnimationFrame(frame);previous=performance.now();pending=0;
      if(contextLost)return;
      if(media.matches)draw(0);else if(visible&&!document.hidden)frame=requestAnimationFrame(animate);
    }
    new ResizeObserver(()=>{if(!contextLost){resize();draw(media.matches?0:elapsed);}}).observe(canvas);
    new IntersectionObserver(([e])=>{visible=e.isIntersecting;schedule();}).observe(canvas);
    media.addEventListener('change',schedule);document.addEventListener('visibilitychange',schedule);
    canvas.addEventListener('webglcontextlost',event=>{
      event.preventDefault();
      contextLost=true;
      cancelAnimationFrame(frame);
      canvas.classList.remove('ready');
    });
    canvas.addEventListener('webglcontextrestored',()=>{
      contextLost=false;
      resize();draw(media.matches?0:elapsed);
      canvas.classList.add('ready');schedule();
    });
    canvas.classList.add('ready');schedule();
  }
  window.ShanbaoStage={mount};
  const canvas=document.getElementById('shanbao-stage');
  if(canvas)try{mount(canvas);}catch(error){console.info('Using the static Shanbao portrait.',error.message);}
})();
