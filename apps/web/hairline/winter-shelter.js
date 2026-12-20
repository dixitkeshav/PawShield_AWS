const {
  Cam, clamp, facing, fit, hull, open, poly, proj, put, rings, rrect, run,
  prism, solid, register, pointer, spring, stepS, unproj,
} = HL;

function mount({stage, svg, read}, value) {
  const camera = Cam(45, .5, 1.76);
  fit(camera, [[0,0,0],[108,86,0],[0,0,106],[108,86,106]], 200, 162);
  const P = proj(camera), front = facing(camera);
  const [base, baseCrease] = rings(0,0,108,86,8,1.8);
  const [blanket, blanketCrease] = rings(24,20,90,75,9,1.8);
  const [back, backCrease] = rings(12,9,99,19,5,1.2);
  const [side, sideCrease] = rings(10,13,22,75,5,1.2);
  const roofFoot = rrect(6,5,103,80,7,8);
  const roofTop = rrect(16,35,94,52,5,8);
  const roofCrease = rrect(18,37,92,50,4,8);
  const roof = spring(7), tilt = spring(0);

  put(solid(svg),prism(P,front,base,baseCrease,0,7));
  put(solid(svg),prism(P,front,back,backCrease,7,41));
  put(solid(svg),prism(P,front,side,sideCrease,7,41));
  const pad = solid(svg);
  put(pad,prism(P,front,blanket,blanketCrease,7,13));
  const lid = solid(svg);
  lid.sil.classList.add("hi");

  let last = "";
  function draw() {
    const pose = roof.x + "," + tilt.x;
    if (pose === last) return;
    last = pose;
    function project(ring, height) {
      return ring.map(({u,v})=>P(u,v,height + roof.x + tilt.x*(u-54)/54));
    }
    put(lid,{
      sil:poly(hull(project(roofFoot,41).concat(project(roofTop,60)))),
      crease:open(project(run(roofCrease,front),60)),
    });
  }

  const loop = register(stage,(dt)=>{
    const moving = stepS(roof,dt) | stepS(tilt,dt);
    draw();
    return Boolean(moving);
  });
  let reach = value;
  function select(point) {
    const [x,y] = point ? unproj(camera,point[0],point[1],42) : [-10,-10];
    const active = x>=0 && x<=110 && y>=0 && y<=87;
    roof.t = active ? reach : 7;
    tilt.t = active ? clamp((x-54)/8,-6,6) : 0;
    pad.sil.classList.toggle("hi",active);
    lid.sil.classList.toggle("hi",!active);
    read.textContent = active ? "Insulated floor" : "rest";
    loop.wake();
  }
  const disposePointer = pointer(stage,{move:select,leave:()=>select(null)});
  draw();
  return {
    set(next) {reach=next;},
    destroy() {disposePointer();loop.unregister();svg.replaceChildren();},
  };
}

hairline({
  name:"winter-shelter",
  means:"A shelter roof lifts toward the pointer to reveal the insulated floor.",
  rules:[1,3,4,5,7,8,9],
  range:[21,34,42],
  tour:[[167,148],[218,145],[245,161],null],
  mount,
});
