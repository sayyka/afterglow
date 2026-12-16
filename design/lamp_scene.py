"""Blender scene for the lamp. Needs the bpy package.

python lamp_scene.py OUT 880 1520 96 light ambient mask
"mask" must come last, because it replaces every material.
"""
import bpy, math, sys, os
from mathutils import Vector
out, W, H, samples, which = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]), sys.argv[5:]
bpy.ops.wm.read_factory_settings(use_empty=True)
S=bpy.context.scene; S.render.engine='CYCLES'; S.cycles.device='CPU'; S.cycles.samples=samples; S.cycles.use_denoising=True
S.cycles.max_bounces=8; S.cycles.sample_clamp_indirect=8; S.cycles.caustics_reflective=False; S.cycles.caustics_refractive=False
S.render.resolution_x, S.render.resolution_y=W,H; S.render.threads_mode='AUTO'
S.view_settings.view_transform='Raw'; S.render.image_settings.file_format='OPEN_EXR'; S.render.image_settings.color_depth='16'
D,C=bpy.data,bpy.context
def mat(name,col,rough=.6,metal=0,**k):
    m=D.materials.new(name); m.use_nodes=True; p=m.node_tree.nodes['Principled BSDF']
    p.inputs['Base Color'].default_value=(*col,1); p.inputs['Roughness'].default_value=rough; p.inputs['Metallic'].default_value=metal
    for a,b in k.items(): p.inputs[a.replace('_',' ')].default_value=b
    return m
def bump(m,scale,strength,dist=.002,stretch=None,detail=6):
    n=m.node_tree; t=n.nodes.new('ShaderNodeTexNoise'); t.inputs['Scale'].default_value=scale; t.inputs['Detail'].default_value=detail
    c=n.nodes.new('ShaderNodeTexCoord'); mp=n.nodes.new('ShaderNodeMapping'); n.links.new(c.outputs['Object'],mp.inputs[0]); n.links.new(mp.outputs[0],t.inputs['Vector'])
    if stretch: mp.inputs['Scale'].default_value=stretch
    b=n.nodes.new('ShaderNodeBump'); b.inputs['Strength'].default_value=strength; b.inputs['Distance'].default_value=dist
    n.links.new(t.outputs[0],b.inputs['Height']); n.links.new(b.outputs[0],n.nodes['Principled BSDF'].inputs['Normal']); return t,mp
def smooth(o):
    for p in o.data.polygons: p.use_smooth=True
def lathe(name,pts,m,steps=128,sub=0):
    me=D.meshes.new(name); v=[];f=[];n=len(pts)
    for i in range(steps):
        a=2*math.pi*i/steps
        v+=[(r*math.cos(a),r*math.sin(a),z) for r,z in pts]
    for i in range(steps):
        for j in range(n-1):
            a=i*n+j;b=((i+1)%steps)*n+j; f.append((a,b,b+1,a+1))
    me.from_pydata(v,[],f); me.update(); o=D.objects.new(name,me); C.collection.objects.link(o); o.data.materials.append(m); smooth(o); return o
def box(name,size,loc,m,bev=.004,rot=(0,0,0)):
    bpy.ops.mesh.primitive_cube_add(size=1,location=loc,rotation=rot); o=C.object; o.name=name; o.scale=size; bpy.ops.object.transform_apply(location=False,rotation=False,scale=True)
    if bev: b=o.modifiers.new('b','BEVEL'); b.width=bev; b.segments=4
    o.data.materials.append(m); return o
# wall: troweled plaster
wall=mat('wall',(.46,.44,.42),.92); bump(wall,5,.35,.02,detail=10)
bpy.ops.mesh.primitive_plane_add(size=8,location=(0,.25,1),rotation=(math.pi/2,0,0)); C.object.data.materials.append(wall)
# table: walnut
wood=mat('wood',(.12,.06,.032),.38); t,mp=bump(wood,7,.10,.0015,(.9,16,1),9)
n=wood.node_tree; r=n.nodes.new('ShaderNodeValToRGB'); r.color_ramp.elements[0].color=(.055,.026,.014,1); r.color_ramp.elements[1].color=(.22,.115,.06,1); r.color_ramp.elements[0].position=.3; r.color_ramp.elements[1].position=.72
n.links.new(t.outputs[0],r.inputs[0]); n.links.new(r.outputs[0],n.nodes['Principled BSDF'].inputs['Base Color'])
box('table',(6,1.4,.06),(0,-.28,-.03),wood,.006)
# lamp: spun metal base and stem, opal glass dome
brass=mat('metal',(.62,.60,.57),.28,1)
opal=mat('opal',(.93,.93,.92),.16,0,Transmission_Weight=0.0,Coat_Weight=.6,Coat_Roughness=.05)
LX=-.062
base=[(0,0),(.083,0),(.086,.003),(.086,.011),(.082,.015),(.02,.019),(.0125,.026),(.0115,.05),(.0115,.215),(.02,.222),(.02,.23),(0,.23)]
b=lathe('base',base,brass); b.location=(LX,0,0)
dome=[]
R,Hh=.148,.118; z0=.206
for i in range(41):
    a=math.pi/2*i/40; dome.append((R*math.cos(a)**.86 if i<40 else 0,z0+Hh*math.sin(a)**.92))
prof=[(.02,z0+.004),(.10,z0-.006),(.138,z0-.007),(.1465,z0-.003)]+dome
d=lathe('dome',prof,opal,160); d.location=(LX,0,0)
sub=d.modifiers.new('s','SUBSURF'); sub.levels=sub.render_levels=1
# record sleeves leaning on the wall
paper=mat('paper',(.80,.80,.80),.55); dark=mat('sleeve2',(.07,.07,.075),.5); vinyl=mat('vinyl',(.012,.012,.013),.3)
tilt=math.radians(12); s=.185
def lean(name,x,y,m,w=s,th=.004,bev=.0012,yaw=0):
    c=Vector((x,y+math.sin(tilt)*w/2,math.cos(tilt)*w/2+.001)); return box(name,(w,th,w),c,m,bev,(-tilt,0,yaw)),c
SY=.25-math.sin(tilt)*s-.006; front,fc=lean('sleeve',.128,SY,paper)
rot=__import__('mathutils').Matrix.Rotation(-tilt,3,'X')
def disc(name,r,th,m,off):
    bpy.ops.mesh.primitive_cylinder_add(vertices=160,radius=r,depth=th,location=fc+rot@Vector((.052,off,0)),rotation=(math.pi/2-tilt,0,0)); o=C.object; o.data.materials.append(m)
    b=o.modifiers.new('b','BEVEL'); b.width=.0004; return o
wn=vinyl.node_tree; wv=wn.nodes.new('ShaderNodeTexWave'); wv.wave_type='RINGS'; wv.rings_direction='Z'; wv.inputs['Scale'].default_value=190
tc=wn.nodes.new('ShaderNodeTexCoord'); wn.links.new(tc.outputs['Object'],wv.inputs[0]); wb=wn.nodes.new('ShaderNodeBump'); wb.inputs['Strength'].default_value=.35; wb.inputs['Distance'].default_value=.0006
wn.links.new(wv.outputs[0],wb.inputs['Height']); wn.links.new(wb.outputs[0],wn.nodes['Principled BSDF'].inputs['Normal'])
disc('vinyl',.0875,.0014,vinyl,.0004)
# camera
cam=D.cameras.new('c'); co=D.objects.new('c',cam); C.collection.objects.link(co); S.camera=co
co.location=(.004,-1.75,.40); tgt=Vector((.004,.1,.075)); co.rotation_euler=(tgt-co.location).to_track_quat('-Z','Y').to_euler(); cam.lens=70; cam.sensor_fit='VERTICAL'; cam.sensor_height=36
cam.dof.use_dof=True; cam.dof.focus_distance=1.79; cam.dof.aperture_fstop=5.6
# lights
w=D.worlds.new('w'); S.world=w; w.use_nodes=True; bg=w.node_tree.nodes['Background']
def area(loc,tg,size,power,col=(1,1,1)):
    l=D.lights.new('a','AREA'); l.size=size; l.energy=power; l.color=col; o=D.objects.new('a',l); C.collection.objects.link(o); o.location=loc; o.rotation_euler=(Vector(tg)-Vector(loc)).to_track_quat('-Z','Y').to_euler(); return o
key=area((-1.5,-.9,1.5),(0,.1,.1),.7,14,(.80,.88,1)); fill=area((1.4,-1.6,.9),(0,.1,.1),1.4,3,(1,.93,.86))
from bpy_extras.object_utils import world_to_camera_view as w2c
def corners():
    from mathutils import Matrix
    rot=Matrix.Rotation(-tilt,3,'X'); C.view_layer.update(); r=[]
    for sx,sz in((-1,1),(1,1),(1,-1),(-1,-1)):
        p=fc+rot@Vector((sx*s/2,-.002,sz*s/2)); u=w2c(S,co,p); r.append((round(u.x,5),round(1-u.y,5)))
    return r
print('CORNERS',corners())
opn=opal.node_tree.nodes['Principled BSDF']
on=opal.node_tree; lw=on.nodes.new('ShaderNodeLayerWeight'); lw.inputs[0].default_value=.5; mr=on.nodes.new('ShaderNodeMapRange'); on.links.new(lw.outputs['Facing'],mr.inputs['Value'])
mr.inputs['From Min'].default_value=0; mr.inputs['From Max'].default_value=1; mr.inputs['To Min'].default_value=2.6; mr.inputs['To Max'].default_value=.75
EL=on.links.new(mr.outputs[0],opn.inputs['Emission Strength'])
for k in which:
    if k=='ambient':
        key.hide_render=fill.hide_render=False; bg.inputs[0].default_value=(.75,.85,1,1); bg.inputs[1].default_value=.05; opn.inputs['Emission Color'].default_value=(0,0,0,1)
    if k=='light':
        key.hide_render=fill.hide_render=True; bg.inputs[1].default_value=0; opn.inputs['Emission Color'].default_value=(1,1,1,1); pass
    if k=='mask':
        S.cycles.samples=32; S.cycles.max_bounces=0
        def em(v):
            m=D.materials.new('e'); m.use_nodes=True; p=m.node_tree.nodes['Principled BSDF']; p.inputs['Base Color'].default_value=(0,0,0,1); p.inputs['Specular IOR Level'].default_value=0; p.inputs['Emission Color'].default_value=(v,v,v,1); p.inputs['Emission Strength'].default_value=1; return m
        w1,b0=em(1),em(0)
        for o in D.objects:
            if o.type=='MESH': o.data.materials.clear(); o.data.materials.append(w1 if o.name=='sleeve' else b0)
        key.hide_render=fill.hide_render=True; bg.inputs[1].default_value=0
    S.render.filepath=f'{out}_{k}.exr'; bpy.ops.render.render(write_still=True)
