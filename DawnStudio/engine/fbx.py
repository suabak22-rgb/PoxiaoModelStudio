"""Invoked only by Blender in an empty background scene."""
import bpy
import json
import sys
import numpy as np
from pathlib import Path
from mathutils import Matrix,Vector
from collections import defaultdict

job=Path(sys.argv[sys.argv.index('--')+1])
out=job/'result'
model=json.loads((job/'model.json').read_text(encoding='utf8'))
data=np.load(job/'mesh.npz',allow_pickle=False)
bpy.ops.wm.read_factory_settings(use_empty=True)
scene=bpy.context.scene
groups=defaultdict(list)
rigs={}

def progress(value,message):
    print(f'PX|{value}|{message}',flush=True)

def armature(group,rig):
    arm=bpy.data.armatures.new(group+'_Skeleton')
    arm.display_type='STICK'
    obj=bpy.data.objects.new(arm.name,arm)
    scene.collection.objects.link(obj)
    groups[group].append(obj)
    obj.select_set(True)
    bpy.context.view_layer.objects.active=obj
    bpy.ops.object.mode_set(mode='EDIT')
    children=defaultdict(list)
    matrices={}
    for name,parent,mat in rig:
        matrices[name]=Matrix(mat)
        if parent:
            children[parent].append(name)
    built={}
    for name,parent,mat in rig:
        bone=arm.edit_bones.new(name)
        built[name]=bone
        if parent:
            bone.parent=built[parent]
        m=matrices[name]
        bone.head=m.translation
        offsets=[matrices[child].translation-bone.head for child in children[name]]
        offsets=[v for v in offsets if v.length>1e-5]
        if name in ('Root_Bone','Move_Transform'):
            delta=Vector((0,0,.1)) if name=='Root_Bone' else Vector((0,.09,0))
        elif offsets:
            delta=min(offsets,key=lambda v:v.length)
            if name=='Bip001 Head':
                delta=Vector((0,0,.14))
            elif name=='Bip001 Pelvis' and 'Bip001 Spine' in matrices:
                delta=matrices['Bip001 Spine'].translation-bone.head
            elif name=='Bip001':
                delta=Vector((0,0,.06))
            if delta.length>.3:delta=delta.normalized()*.08
        elif bone.parent:
            delta=bone.head-bone.parent.head
            delta=delta.normalized()*max(.003,min(.025,delta.length*.45))
        else:
            delta=m.to_3x3().col[0].copy()*.025
        if delta.length<.0001:delta=Vector((0,0,.012))
        bone.tail=bone.head+delta
        axis=m.to_3x3().col[2]
        if abs(axis.dot(delta.normalized()))>.97:axis=m.to_3x3().col[1]
        bone.align_roll(axis)
    mapping={n:b.name for n,b in built.items()}
    bpy.ops.object.mode_set(mode='OBJECT')
    if len(arm.bones)!=len(rig):
        raise ValueError(f'{group} 骨骼数量校验失败')
    return obj,mapping

def material(entry,mesh):
    mat=bpy.data.materials.new(entry['name'].replace('_mesh','_mat'))
    mat.use_nodes=True
    mesh.materials.append(mat)
    tree=mat.node_tree
    bs=tree.nodes.get('Principled BSDF')
    bs.inputs['Roughness'].default_value=.65
    bs.inputs['Specular IOR Level'].default_value=.22
    if entry['texture']:
        tex=tree.nodes.new('ShaderNodeTexImage')
        tex.image=bpy.data.images.load(str(out/'贴图'/entry['texture']),check_existing=True)
        tex.location=(-580,340)
        tex.image.alpha_mode='CHANNEL_PACKED'
        tree.links.new(tex.outputs['Color'],bs.inputs['Base Color'])
    elif 'shizhidaji' in entry['name'].lower() and entry['group']=='角色':
        color=(.98,.65,.53,1) if '_body_' in entry['name'] else (.978,.647,.802,1)
        bs.inputs['Base Color'].default_value=color
        mat.diffuse_color=color

def add_mesh(entry):
    tag=entry['tag']
    name=entry['name']
    group=entry['group']
    mesh=bpy.data.meshes.new(name)
    obj=bpy.data.objects.new(name,mesh)
    obj['来源']=entry['source']
    obj['分类']=group
    scene.collection.objects.link(obj)
    groups[group].append(obj)
    mesh.from_pydata(data[tag+'co'].tolist(),[],data[tag+'faces'].tolist())
    mesh.update()
    loops=np.empty(len(mesh.loops),dtype=np.int32)
    mesh.loops.foreach_get('vertex_index',loops)
    for i,coords in enumerate(data[tag+'uv']):
        uv=mesh.uv_layers.new(name='UVMap' if i==0 else f'UVMap.{i:03d}',do_init=False)
        uv.data.foreach_set('uv',np.ascontiguousarray(coords[loops],dtype=np.float32).ravel())
    if mesh.uv_layers:
        mesh.uv_layers.active_index=0
        mesh.uv_layers[0].active_render=True
    if tag+'col' in data:
        attr=mesh.color_attributes.new(name='Color',type='BYTE_COLOR',domain='CORNER')
        colors=data[tag+'col'][loops].astype(np.float32)
        if colors.max()>1:colors/=255
        attr.data.foreach_set('color_srgb',colors.ravel())
    if tag+'normal' in data:
        mesh.polygons.foreach_set('use_smooth',np.ones(len(mesh.polygons),dtype=bool))
        mesh.normals_split_custom_set_from_vertices(data[tag+'normal'].tolist())
    if entry['bones']:
        arm,mapping=rigs[group]
        obj.parent=arm
        obj.modifiers.new('Skeleton','ARMATURE').object=arm
        weights=[obj.vertex_groups.new(name=mapping[n]) for n in entry['bones']]
        for i,(ws,js) in enumerate(zip(data[tag+'weights'],data[tag+'joints'])):
            for w,j in zip(ws,js):
                if w>0:weights[j].add([i],float(w),'ADD')
    material(entry,mesh)
    mesh.update()

def export(name,objects):
    bpy.ops.object.select_all(action='DESELECT')
    for o in objects:o.select_set(True)
    path=out/(name+'.fbx')
    result=bpy.ops.export_scene.fbx(filepath=str(path),use_selection=True,
        object_types={'ARMATURE','MESH'},use_mesh_modifiers=False,add_leaf_bones=False,
        armature_nodetype='NULL',bake_anim=False,path_mode='COPY',embed_textures=True,
        apply_scale_options='FBX_SCALE_UNITS',axis_forward='-Z',axis_up='Y',
        use_tspace=False,mesh_smooth_type='OFF',use_custom_props=True)
    if 'FINISHED' not in result or not path.is_file() or path.stat().st_size<2048:
        raise RuntimeError(f'{name} 写入 FBX 失败')

progress(70,'创建骨骼层级')
for group,rig in model['rigs'].items():
    rigs[group]=armature(group,rig)
for i,entry in enumerate(model['meshes']):
    if i%20==0:progress(72+int(i/len(model['meshes'])*14),f'写入网格和权重  {i+1} / {len(model["meshes"])}')
    add_mesh(entry)
bpy.context.view_layer.update()
for i,(group,items) in enumerate(groups.items()):
    progress(86+i*2,'导出 '+group+'.fbx')
    export(group,items)
if len(groups)>1 or '角色' not in groups:
    progress(95,'合并全部模型')
    export('全部模型',list(scene.objects))
progress(98,'检查导出文件')
