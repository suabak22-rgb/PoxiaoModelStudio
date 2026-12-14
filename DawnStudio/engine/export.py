import csv
import json
import re
import sys
import traceback
from collections import Counter, defaultdict
from pathlib import Path
engine=Path(__file__).absolute().parent
sys.path[:0]=[str(engine),str(engine/'vendor')]
import numpy as np
from catalog import scan,select,unroll,need
from geometry import objects,rig_candidates,mesh,decode_texture

def status(percent,text):
    print(f'PX|{percent}|{text}',flush=True)

def safe(name):
    name=re.sub(r'[^\w.()\-一-龥]+','_',name).strip(' .')[:100]
    return name or 'item'

class Report:
    def __init__(self):
        self.errors=[]
        self.entries=[]
        self.counts=Counter()
    def warn(self,where,message):
        self.errors.append(f'{where}  {message}')
    def add(self,category,source,label,path,color=''):
        self.counts[category]+=1
        self.entries.append([category,source,label,path,color])
    def save(self,out):
        with (out/'资源清单.csv').open('w',encoding='utf-8-sig',newline='') as f:
            writer=csv.writer(f)
            writer.writerow(['类别','来源包 / 文件','对象','导出文件','已关联颜色贴图'])
            writer.writerows([[("'"+x if x.startswith(('=','+','-','@')) else x) for x in row] for row in self.entries])
        if self.errors:
            (out/'导出提示.txt').write_text('\n'.join(self.errors),encoding='utf-8-sig')

def texture_files(resources,out,report):
    folder=out/'贴图'
    folder.mkdir(exist_ok=True)
    by_name=defaultdict(list)
    for db,key,name,d in resources:
        if name.endswith('.ress'):
            by_name[name].append((db,key,d))
    textures={}
    used=set()
    consumed=set()
    for db,key,name,d in resources:
        if name.endswith('.ress') or d[8:12]!=b'\0\0\0\x11' or d[41:42] not in (b'\x1c',b'Y'):continue
        origin=f'{db}/{name}'
        try:
            candidates=by_name[name+'.ress']
            need(candidates,'缺少对应 .resS 贴图数据')
            target=next((x for x in candidates if (x[0],x[1]) not in consumed and x[0]==db),candidates[0])
            consumed.add(target[:2])
            obj=objects(d)[0]
            is_cube=obj.type.name=='Cubemap'
            label=safe(Path(name).stem)
            unique=label if label not in used else f'{label}_{db}_{key:x}'
            used.add(unique)
            for i,image in enumerate(decode_texture(obj.get_raw_data(),target[2],is_cube)):
                suffix=('_PX','_NX','_PY','_NY','_PZ','_NZ')[i] if is_cube else ''
                filename=unique+suffix+'.png'
                if not is_cube and re.search(r'_(show|mid|low)_d\d*$',label):
                    if image.mode=='RGBA' and image.getextrema()[3]!=(255,255):
                        extra=unique+'_RGBA.png'
                        image.save(folder/extra)
                        report.add('贴图',origin,label+'_RGBA','贴图/'+extra)
                    image=image.convert('RGB')
                image.save(folder/filename,compress_level=2)
                if not is_cube:
                    textures.setdefault(label,filename)
                report.add('贴图',origin,label+suffix,'贴图/'+filename)
        except Exception as e:
            report.warn(origin,e)
    for name,candidates in by_name.items():
        for db,key,raw in candidates:
            if (db,key) not in consumed:
                report.warn(f'{db}/{name}','没有匹配到纹理头')
    return textures

def find_color(entry,textures):
    src=Path(entry['file']).stem
    stem=entry['name'].lower().lstrip('_')
    candidates=[re.sub(r'_mesh(\d*)$',r'_d\1',stem),stem+'_d',src+'_d',src+'_d01',src]
    if stem.endswith('mesh02') and src+'_d02' not in textures:
        candidates=candidates[:2]+[src+'_d02']
    for option in candidates:
        if option in textures:
            return textures[option]
    return ''

def read_geometry(resources,core,prefs,report,direct):
    groups=defaultdict(list)
    candidates=[]
    for db,key,name,d in resources:
        if name.endswith('.ress') or len(d)<48:continue
        origin=f'{db}/{name}'
        try:
            if name in prefs and d[41]==1:
                candidates.extend((name,t) for t in rig_candidates(d))
                continue
            if name.endswith('.prefab'):continue
            if d[41]!=43 and not (name.endswith('.fbx') and d[41] not in (74,90)):continue
            for obj in objects(d):
                if obj.type.name!='Mesh':continue
                try:
                    m=mesh(obj.get_raw_data())
                    m.update(file=name,origin=origin)
                    if core.fullmatch(name):
                        group='角色'
                    elif 'showhall' in name or 'showhall' in m['name'].lower():
                        group='展示场景'
                    elif m['weights'] is not None or re.search('_(mid|low|show)\\d*\\.fbx$',name):
                        group='其他模型'
                    else:
                        group='特效与道具'
                    groups[group].append(m)
                except Exception as e:
                    report.warn(origin+' / '+str(obj.path_id),e)
        except Exception as e:
            report.warn(origin,e)
    main=groups.get('角色',[])
    need(direct or main,'未读到角色网格。'+(' '.join(report.errors[:2])))
    wanted={k for m in main for k in m['hashes']}
    def score(entry):
        n,t=entry
        return len(wanted & t.keys()),-prefs.index(n)
    name,rig=max(candidates,key=score,default=('',{}))
    if not wanted.intersection(rig):rig={}
    return groups,rig

reflect=np.diag([-1.,1.,1.,1.])
def bundle(groups,rig,textures,tmp,report):
    meta=[]
    rigs={}
    arrays={}
    for group,parts in groups.items():
        skeleton=rig.copy() if group=='角色' else {}
        for m in parts:
            if m['weights'] is None:continue
            for k,bind in zip(m['hashes'],m['bind']):
                if k not in skeleton:
                    if group=='角色':
                        report.warn(m['origin'],f'缺少原始层级，按逆绑定矩阵补建骨骼 {k:08x}')
                    skeleton[k]=(f'Bone_{k:08x}',None,np.linalg.inv(bind))
        names={}
        taken=set()
        records=[]
        for k,(bone,parent,world) in skeleton.items():
            n=bone if bone not in taken else f'{bone[:44]}_{k:08x}'
            names[k]=n
            taken.add(n)
            records.append([n,names.get(parent,''),(reflect@world@reflect).tolist()])
        if records:rigs[group]=records
        for m in parts:
            tag=str(len(meta))+'_'
            co=m['co']
            normal=m['normal']
            bones=[]
            if m['weights'] is not None:
                bones=[names[h] for h in m['hashes']]
                fix=np.stack([skeleton[k][2]@bp for k,bp in zip(m['hashes'],m['bind'])])
                if np.isfinite(fix).all() and np.max(np.abs(fix-np.eye(4)))<.12:
                    rest=np.einsum('nk,nkij->nij',m['weights'],fix[m['joints']])
                    co=np.einsum('nij,nj->ni',rest[:,:3,:3],co)+rest[:,:3,3]
                    if normal is not None:
                        normal=np.einsum('nij,nj->ni',rest[:,:3,:3],normal)
                elif group=='角色':
                    report.warn(m['origin'],'绑定姿势差异较大，保留网格原坐标')
                arrays[tag+'weights']=m['weights']
                arrays[tag+'joints']=m['joints']
            if normal is not None and np.isfinite(normal).all():
                normals=normal*[-1,1,1]
                arrays[tag+'normal']=normals/np.maximum(np.linalg.norm(normals,axis=1,keepdims=True),1e-8)
            arrays[tag+'co']=co*[-1,1,1]
            arrays[tag+'faces']=m['faces'][:,::-1]
            arrays[tag+'uv']=np.array([np.nan_to_num(uv[:,:2]) for uv in m['uv'] if uv.shape[1]>=2])
            if m['col'] is not None and m['col'].shape[1]==4:
                arrays[tag+'col']=m['col']
            label=m['name'].replace('\0','') or Path(m['file']).stem
            png=find_color(m,textures)
            meta.append(dict(name=label,tag=tag,group=group,bones=bones,texture=png,source=m['origin']))
            report.add(group,m['origin'],label,group+'.fbx',png)
    np.savez(tmp/'mesh.npz',**arrays)
    (tmp/'model.json').write_text(json.dumps(dict(rigs=rigs,meshes=meta)),encoding='utf8')
    return len(rigs.get('角色',[]))

def execute(request,tmp):
    report=Report()
    status(4,'读取资源索引')
    root,dbs,rows=scan(request['root'],report.warn)
    if not request.get('prefix'):
        need(rows,'未发现展示模型。请使用包含索引和分片的完整资源包。')
        return dict(root=str(root),rows=rows,warnings=report.errors)
    row=next((r for r in rows if r['prefix']==request['prefix']),None)
    need(row,'选择的皮肤已不在该资源库中，请刷新。')
    out=tmp/'result'
    out.mkdir()
    status(10,'查找角色、场景和跨包资源')
    selected,core,prefs=select(dbs,row,request['full'],request['whole'])
    data=[]
    for i,db in enumerate(sorted(selected,key=lambda p:p.stem!=row['db'])):
        status(12+int(i*34/len(selected)),f'读取 {db.stem}  ·  {i+1} / {len(selected)}')
        data.extend((db.stem,k,n,d) for k,n,d in unroll(db,selected[db],report.warn))
    status(47,'解码角色与特效网格')
    groups,rig=read_geometry(data,core,prefs,report,row['id']==-1)
    status(54,'还原贴图与立方体纹理')
    textures=texture_files(data,out,report)
    need(groups or report.counts['贴图'],'未读取到可导出的模型或纹理。'+' '.join(report.errors[:2]))
    status(66,'匹配骨骼和顶点权重')
    bones=bundle(groups,rig,textures,tmp,report)
    report.save(out)
    return dict(counts=report.counts,bones=bones,warnings=report.errors,packages=len(selected),
                meshes=sum(len(parts) for parts in groups.values()))

if __name__=='__main__':
    tmp=Path(sys.argv[1])
    try:
        result=execute(json.loads((tmp/'request.json').read_text(encoding='utf-8-sig')),tmp)
        (tmp/'response.json').write_text(json.dumps(result,ensure_ascii=False),encoding='utf8')
    except Exception as exc:
        traceback.print_exc()
        print('PXERROR|'+str(exc),flush=True)
        sys.exit(1)
