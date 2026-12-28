// Orthographic WebGL viewport. Rendering and picking share geometry and depth testing.
export function viewport(canvas, inspect, onProject) {
  const gl = canvas.getContext('webgl', {antialias:true, preserveDrawingBuffer:true});
  if (!gl) throw Error('需要浏览器启用 WebGL');
  const program = gl.createProgram();
  function shader(type, src) {
    const s = gl.createShader(type);
    gl.shaderSource(s,src); gl.compileShader(s);
    if (!gl.getShaderParameter(s,gl.COMPILE_STATUS)) throw Error(gl.getShaderInfoLog(s));
    gl.attachShader(program,s);
  }
  shader(gl.VERTEX_SHADER, `
    attribute vec3 point, normal;
    uniform vec3 center, axis, origin, shift, color;
    uniform vec2 scale;
    uniform float yaw, pitch, angle, pick;
    varying vec3 tint, direction;
    vec3 rotate(vec3 v) {
      return v*cos(angle)+cross(axis,v)*sin(angle)+axis*dot(axis,v)*(1.0-cos(angle));
    }
    void main(){
      vec3 p=rotate(point-origin)+origin+shift-center;
      float x=cos(yaw)*p.x-sin(yaw)*p.y;
      float y=sin(yaw)*p.x+cos(yaw)*p.y;
      gl_Position=vec4(x*scale.x,(y*sin(pitch)+p.z*cos(pitch))*scale.y,
                       (y*cos(pitch)-p.z*sin(pitch))*min(scale.x,scale.y)*0.05,1.0);
      vec3 light=normalize(vec3(-0.3,-0.55,0.8));
      vec3 n=rotate(normal);
      float ny=sin(yaw)*n.x+cos(yaw)*n.y;
      direction=vec3(cos(yaw)*n.x-sin(yaw)*n.y, ny*sin(pitch)+n.z*cos(pitch),ny*cos(pitch)-n.z*sin(pitch));
      tint=pick>0.0 ? vec3(pick/255.0,0.,0.) : color*(0.70+0.3*dot(rotate(normal),light));
    }`);
  shader(gl.FRAGMENT_SHADER, `precision mediump float; varying vec3 tint, direction;
    uniform float striped;
    void main(){
      vec3 r=reflect(vec3(0.,0.,1.),normalize(direction));
      float band=smoothstep(-.12,.12,sin((r.x+.35*r.y)*44.));
      gl_FragColor=vec4(mix(tint,mix(vec3(.05,.13,.21),vec3(.96,.98,1.),band),striped),1.);
    }`);
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program,gl.LINK_STATUS)) throw Error(gl.getProgramInfoLog(program));
  gl.useProgram(program); gl.enable(gl.DEPTH_TEST); gl.disable(gl.DITHER);
  const u = key => gl.getUniformLocation(program,key);
  const points=gl.getAttribLocation(program,'point'), normals=gl.getAttribLocation(program,'normal');
  gl.enableVertexAttribArray(points); gl.enableVertexAttribArray(normals);
  let striped=false;
  let items=[], span=1, center=[0,0,0], yaw, pitch, zoom, motion, position, selected;
  function home(){ yaw=-0.34; pitch=0.60; zoom=1; draw(); }
  function load(report){
    for (const obj of items) gl.deleteBuffer(obj.buffer);
    items=Object.entries(report.meshes).map(([name,{vertices,triangles,normals: smooth}])=>{
      const data=new Float32Array(triangles.length*6);
      for(let i=0;i<triangles.length;i+=3){
        const [a,b,c]=triangles.slice(i,i+3).map(k=>vertices.slice(k*3,k*3+3));
        const [x,y,z]=b.map((v,j)=>v-a[j]), [l,m,n]=c.map((v,j)=>v-a[j]);
        const normal=[y*n-z*m,z*l-x*n,x*m-y*l], len=Math.hypot(...normal)||1;
        [a,b,c].forEach((pt,j)=>data.set([...pt,...(smooth?smooth.slice(triangles[i+j]*3,triangles[i+j]*3+3):normal.map(v=>v/len))],6*(i+j)));
      }
      const buffer=gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER,buffer);
      gl.bufferData(gl.ARRAY_BUFFER,data,gl.STATIC_DRAW);
      return {buffer,name,count:triangles.length};
    });
    const boxes=Object.values(report.parts).map(p=>p.bbox);
    const lo=[0,1,2].map(i=>Math.min(...boxes.map(b=>b[i])));
    const hi=[0,1,2].map(i=>Math.max(...boxes.map(b=>b[i+3])));
    center=lo.map((v,i)=>(v+hi[i])/2); span=Math.hypot(...lo.map((v,i)=>hi[i]-v));
    selected=null; inspect(null);
  }
  function draw(picking=false){
    const w=canvas.width,h=canvas.height;
    gl.viewport(0,0,w,h); gl.clear(gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT);
    if (!motion) return;
    const scale=1.83*Math.min(w,h*1.4)*zoom/span;
    if(onProject)onProject(point=>{
      const [dx,dy,dz]=point.map((q,k)=>q-center[k]);
      const x=Math.cos(yaw)*dx-Math.sin(yaw)*dy;
      const y=(Math.sin(yaw)*dx+Math.cos(yaw)*dy)*Math.sin(pitch)+dz*Math.cos(pitch);
      return [(w/2+scale*x/2)*canvas.clientWidth/w,(h/2-scale*y/2)*canvas.clientHeight/h];
    });
    gl.uniform1f(u('striped'),striped&&!picking?1:0);
    gl.uniform2f(u('scale'),scale/w,scale/h); gl.uniform3fv(u('center'),center);
    gl.uniform1f(u('pitch'),pitch); gl.uniform1f(u('yaw'),yaw);
    gl.uniform3fv(u('origin'),motion.origin); gl.uniform3fv(u('axis'),motion.axis);
    items.forEach(({name,buffer,count},index)=>{
      const active=name===motion.part, q=active?position:0;
      gl.uniform1f(u('angle'),motion.kind==='hinge'?q*Math.PI/180:0);
      gl.uniform3fv(u('shift'),motion.axis.map(v=>motion.kind==='slide'?v*q:0));
      gl.uniform1f(u('pick'),picking?index+1:0);
      gl.uniform3fv(u('color'),selected===name?[1,.68,.17]:active?[.08,.72,.64]:
        motion.obstacles.includes(name)?[.41,.56,.73]:[.67,.77,.85]);
      gl.bindBuffer(gl.ARRAY_BUFFER,buffer);
      gl.vertexAttribPointer(points,3,gl.FLOAT,false,24,0); gl.vertexAttribPointer(normals,3,gl.FLOAT,false,24,12);
      gl.drawArrays(gl.TRIANGLES,0,count);
    });
  }
  new ResizeObserver(()=>{
    canvas.width=Math.max(1,canvas.clientWidth*devicePixelRatio);
    canvas.height=Math.max(1,canvas.clientHeight*devicePixelRatio); draw();
  }).observe(canvas);
  let start;
  canvas.onpointerdown=e=>{start=[e.clientX,e.clientY,yaw,pitch];canvas.setPointerCapture(e.pointerId);};
  canvas.onpointermove=e=>{
    if(!start)return;
    yaw=start[2]+(e.clientX-start[0])/120; pitch=start[3]+(e.clientY-start[1])/120; draw();
  };
  canvas.onpointercancel=()=>{start=null;};
  canvas.onpointerup=e=>{
    if(start && Math.hypot(e.clientX-start[0],e.clientY-start[1])<4){
      const rect=canvas.getBoundingClientRect(), pixel=new Uint8Array(4);
      draw(true); gl.readPixels((e.clientX-rect.left)*canvas.width/rect.width,
        (rect.bottom-e.clientY)*canvas.height/rect.height,1,1,gl.RGBA,gl.UNSIGNED_BYTE,pixel);
      selected=items[pixel[0]-1]?.name; inspect(selected); draw();
    }
    start=null;
  };
  canvas.onwheel=e=>{e.preventDefault();zoom=Math.max(.2,Math.min(6,zoom*Math.exp(-e.deltaY*.001)));draw();};
  home();
  return {load,home,stripes(value){striped=value;draw();},show(m,q){motion=m;position=q;draw();}};
}
