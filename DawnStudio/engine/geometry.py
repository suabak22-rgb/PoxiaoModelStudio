import os
import struct
import sys
import zlib
from pathlib import Path
import numpy as np
from catalog import need

runtime=os.add_dll_directory(str(Path(sys.executable).parents[3]))
import DracoPy
import UnityPy
import texture2ddecoder
from PIL import Image

def u(b,pos):
    return struct.unpack_from('<I',b,pos)[0]

def align(pos):
    return (pos+3)&~3

def objects(d):
    # This build sets the type-tree flag but omits the tree itself.
    need(d[8:12]==b'\0\0\0\x11' and d[20:25]==b'2017.', '非 2017 Unity 数据')
    end=d.index(b'\0',20,60)
    env=UnityPy.load(d[:end+5]+b'\0'+d[end+6:])
    need(env.objects,'未读到 Unity 对象表')
    return env.objects

def decode_texture(b,chunk,cube):
    p=align(u(b,0)+4)
    w,h,size,fmt,levels=struct.unpack_from('<5I',b,p+12)
    need(0<w<=16384 and 0<h<=16384 and w*h<=67108864,'尺寸超出范围')
    count=6 if cube else 1
    need(len(chunk)>=size*count and size>0,'外部纹理长度不足')
    for i in range(count):
        raw=chunk[i*size:(i+1)*size]
        if 48<=fmt<=59:
            block=(4,5,6,8,10,12)[(fmt-48)%6]
            need(len(raw)>=((w+block-1)//block)*((h+block-1)//block)*16,'ASTC 块长度不足')
            pixels=texture2ddecoder.decode_astc(raw,w,h,block,block)
            image=Image.frombytes('RGBA',(w,h),pixels,'raw','BGRA')
        elif fmt in (1,3,4,5,14):
            mode={1:'L',3:'RGB',4:'RGBA',5:'ARGB',14:'BGRA'}[fmt]
            image=Image.frombytes('RGBA' if len(mode)==4 else mode,(w,h),raw,'raw',mode)
        elif fmt in (34,45,47):
            decoder={34:texture2ddecoder.decode_etc1,45:texture2ddecoder.decode_etc2,47:texture2ddecoder.decode_etc2a8}[fmt]
            need(len(raw)>=((w+3)//4)*((h+3)//4)*(16 if fmt==47 else 8),'ETC 块长度不足')
            image=Image.frombytes('RGBA',(w,h),decoder(raw,w,h),'raw','BGRA')
        else:
            raise ValueError(f'未支持的纹理格式 {fmt}')
        yield image.transpose(Image.Transpose.FLIP_TOP_BOTTOM)

def skin_data(b,pos,nv,idx):
    need(u(b,pos)==nv,'蒙皮与网格顶点数不同')
    need(np.array_equal(np.sort(idx),np.arange(nv)),'顶点重排表不完整')
    skin=np.frombuffer(b,dtype=[('w','<4f'),('i','<4i')],offset=pos+4,count=nv)[idx]
    return skin['w'],skin['i']

def draco_mesh(b,start,has_skin):
    pos=b.index(b'DRACO',start)
    size=u(b,pos-4)
    need(size<=len(b)-pos,'Draco 长度无效')
    model=DracoPy.decode(b[pos:pos+size])
    attrs=model.attributes
    xyz=model.points.copy()
    faces=model.faces.copy()
    normals=next((a['data'].copy() for a in attrs if a['attribute_type']==1),None)
    uv=[a['data'].copy() for a in attrs if a['attribute_type']==3]
    color=next((a['data'].copy() for a in attrs if a['attribute_type']==2),None)
    weights=joints=None
    if has_skin:
        perm=attrs[-1]['data'].astype(np.int32)
        need(perm.shape[1] in (1,2,4),'未知的顶点映射')
        idx=perm[:,0].copy()
        for i in range(1,perm.shape[1]):
            idx+=perm[:,i]<<(8*i)
        weights,joints=skin_data(b,align(pos+size)+8,len(xyz),idx)
    return xyz,faces,normals,uv,color,weights,joints

def packed_mesh(b,position,submeshes):
    """Unity's bit-packed mesh layout follows the empty vertex buffers."""
    from UnityPy.classes.generated import PackedBitVector
    from UnityPy.helpers.PackedBitVector import unpack_floats,unpack_ints
    def vector(floating):
        nonlocal position
        n=u(b,position)
        position+=4
        scale=origin=None
        if floating:
            scale,origin=struct.unpack_from('<ff',b,position)
            position+=8
        length=u(b,position)
        position+=4
        data=b[position:position+length]
        position=align(position+length)
        width=b[position]
        position+=4
        need(width<=32 and n<=8000000 and n*width<=len(data)*8,'压缩顶点块无效')
        v=PackedBitVector(m_Data=data,m_NumItems=n,m_BitSize=width,m_Range=scale,m_Start=origin)
        return np.array(unpack_floats(v) if floating else unpack_ints(v),dtype=np.float32 if floating else np.int32)
    xyz=vector(True).reshape(-1,3)
    points=len(xyz)
    need(points>0,'空顶点数据')
    tex=vector(True)
    xy=vector(True).reshape(-1,2)
    vector(True) # tangent
    weights=vector(False)
    signs=vector(False)
    vector(False) # tangent signs
    colors=vector(True)
    bone_indices=vector(False)
    need(not len(weights) and not len(bone_indices),'暂不支持位压缩骨骼权重')
    indices=vector(False)
    info=u(b,position)
    uv=[]
    start=0
    for channel in range(8):
        flags=(info>>(channel*4))&15
        if info and not flags&4:continue
        size=1+(flags&3) if info else 2
        end=start+points*size
        if end>len(tex):break
        uv.append(tex[start:end].reshape(points,size))
        start=end
    normals=None
    if len(xy)==points and len(signs)==points:
        z=np.sqrt(np.maximum(0,1-(xy*xy).sum(axis=1)))
        normals=np.column_stack([xy,np.where(signs,z,-z)])
    faces=[]
    for offset,count,kind,base,first,vertices in submeshes:
        need(kind==0 and count%3==0,'非三角面拓扑')
        faces.append(indices[offset//2:offset//2+count].reshape(-1,3)+base)
    color=colors.reshape(points,4) if len(colors)==points*4 else None
    return xyz,np.concatenate(faces),normals,uv,color,None,None

def plain_mesh(b,start,submeshes,has_skin):
    # Standard index buffer with a game-specific header before the vertex streams.
    p=start+192
    size=u(b,p)
    if size==0 and not has_skin and b[start+4] in (1,2,3):
        return packed_mesh(b,p+24+4*u(b,p+16),submeshes)
    n=sum(s[1] for s in submeshes)
    need(size in (n*2,n*4) and n>0,'索引长度异常')
    itemsize=size//n
    indices=np.frombuffer(b,dtype='<u'+str(itemsize),count=n,offset=p+4).astype(np.int32)
    faces=[]
    for offset,count,kind,base,first,vertices in submeshes:
        need(kind==0 and count%3==0,'非三角面拓扑')
        begin=offset//itemsize
        faces.append(indices[begin:begin+count].reshape(-1,3)+base)
    p=align(p+4+size)
    skin_count=u(b,p)
    weights=joints=None
    if has_skin and skin_count:
        weights,joints=skin_data(b,p,skin_count,np.arange(skin_count))
    p+=4+skin_count*32
    mask,nv,nch=struct.unpack_from('<III',b,p)
    need(0<nv<=2000000 and nch<=32,'顶点表无效')
    layout=[]
    for i in range(nch):
        stream,offset,fmt,dim=struct.unpack_from('4B',b,p+12+4*i)
        dim&=15
        if not dim:continue
        need(fmt in (0,1,2,3,4) and dim<=4,'未知顶点格式')
        dtype=np.dtype(('<f4','<f2','u1','u1','<u4')[fmt])
        layout.append((i,stream,offset,dtype,dim))
    p+=12+4*nch
    end=p+4+u(b,p)
    p+=4
    attrs={}
    start_of_streams=p
    streams=sorted({s[1] for s in layout})
    required=sum(max(o+t.itemsize*dim for i,s,o,t,dim in layout if s==stream)*nv for stream in streams)
    for stream in streams:
        channels=[s for s in layout if s[1]==stream]
        stride=max(o+t.itemsize*dim for i,s,o,t,dim in channels)
        need(p+stride*nv<=end<=len(b),'顶点数据缺失')
        for i,_,offset,dtype,dim in channels:
            arr=np.ndarray((nv,dim),dtype,buffer=b,offset=p+offset,strides=(stride,dtype.itemsize))
            attrs[i]=arr.copy() if i==2 else arr.astype(np.float32)
        p+=stride*nv
        if required!=end-start_of_streams:
            p=start_of_streams+((p-start_of_streams+15)&~15)
    normals=attrs[1][:,:3] if 1 in attrs else None
    return attrs[0][:,:3],np.concatenate(faces),normals,[attrs[i][:,:2] for i in (3,4,5,6,8,9,10,11) if i in attrs],attrs.get(2),weights,joints

def mesh(b):
    name=b[4:4+u(b,0)].decode('utf8','replace')
    p=align(4+u(b,0))
    n=u(b,p)
    need(0<n<10000,'缺少子网格')
    subs=[struct.unpack_from('<6I',b,p+4+48*i) for i in range(n)]
    p+=4+n*48
    for stride in (40,12):
        p+=4+stride*u(b,p)
    channels=u(b,p)
    p+=4
    for _ in range(channels):
        p=align(p+4+u(b,p))+12
    p+=4+4*u(b,p)
    nb=u(b,p)
    need(nb<10000,'异常骨骼数')
    inv=np.frombuffer(b,'<f4',count=nb*16,offset=p+4).reshape(-1,4,4).copy()
    p+=4+64*nb
    nkeys=u(b,p)
    need(nkeys<10000,'骨骼键数量异常')
    hashes=struct.unpack_from(f'<{nkeys}I',b,p+4)
    p+=4+nkeys*4
    decoder=draco_mesh if b'DRACO' in b[p:p+320] else plain_mesh
    values=decoder(b,p,nb>0) if decoder==draco_mesh else decoder(b,p,subs,nb>0)
    co,faces,normal,uv,col,weights,joints=values
    need(faces.size and faces.min()>=0 and faces.max()<len(co) and np.isfinite(co).all(),'无效坐标或面索引')
    need(faces.size==sum(s[1] for s in subs),'索引数量不一致')
    if weights is not None:
        need(len(weights)==len(co) and np.allclose(weights.sum(1),1,atol=.002) and weights.min()>=0,'蒙皮权重异常')
        joints[weights==0]=0
        need(joints.min()>=0 and joints.max()<nb and nkeys==nb,'骨骼引用越界')
    return dict(name=name,co=co,faces=faces,normal=normal,uv=uv,col=col,weights=weights,joints=joints,bind=inv,hashes=hashes)

def matrix(t):
    x,y,z,w=[getattr(t.m_LocalRotation,a) for a in 'xyzw']
    m=np.eye(4)
    m[:3,:3]=np.array([
        [1-2*(y*y+z*z),2*(x*y-z*w),2*(x*z+y*w)],
        [2*(x*y+z*w),1-2*(x*x+z*z),2*(y*z-x*w)],
        [2*(x*z-y*w),2*(y*z+x*w),1-2*(x*x+y*y)]])
    m[:3,:3]*=np.array([getattr(t.m_LocalScale,a) for a in 'xyz'])
    m[:3,3]=[getattr(t.m_LocalPosition,a) for a in 'xyz']
    return m

def rig_candidates(d):
    obs=objects(d)
    gos={o.path_id:o.read().m_Name for o in obs if o.type.name=='GameObject'}
    transforms={o.path_id:o.read() for o in obs if o.type.name=='Transform'}
    paths={}
    def path(key):
        if key not in paths:
            t=transforms[key]
            parent=t.m_Father.path_id
            paths[key]=(path(parent)+'/' if parent in transforms else '')+gos[t.m_GameObject.path_id]
        return paths[key]
    tree={path(k):v for k,v in transforms.items()}
    for depth in (2,1,0,3):
        lookup={}
        for k in sorted(tree,key=lambda s:s.count('/')):
            if k.count('/')<depth:continue
            local='/'.join(k.split('/')[depth:])
            key=zlib.crc32(local.encode())
            parent=zlib.crc32(local.rsplit('/',1)[0].encode()) if '/' in local else None
            world=lookup[parent][2]@matrix(tree[k]) if parent is not None else np.eye(4)
            lookup[key]=(local.split('/')[-1],parent,world)
        yield lookup
