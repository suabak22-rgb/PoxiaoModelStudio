"""Index the mobile QtsVFS databases and discover display model sets."""
import mmap
import re
import struct
from collections import defaultdict
from pathlib import Path
import lz4.block

# Names are UI labels only. Packages, skin prefixes and parts come from the user's index.
LABELS = {
    2:'男角色', 3:'女角色', 4:'少女', 10:'李白 青莲剑仙', 11:'李信 谋世之战', 12:'大乔 沧海之曜',
    13:'安琪拉 炽焰之灵', 14:'马可波罗 远游之枪', 16:'后羿', 18:'铠 破灭刃锋', 19:'上官婉儿',
    21:'程咬金 热烈之斧', 22:'花木兰 水晶猎龙者', 23:'花木兰', 25:'小乔 甜甜微风', 26:'诸葛亮',
    27:'李元芳 王都密探', 28:'狄仁杰 断案大师', 31:'鲁班七号 机关造物', 32:'红霸服 猩红守护者',
    33:'亚瑟', 36:'孙悟空 齐天大圣', 37:'澜 鲨之猎刃', 38:'露娜', 39:'铠 曙光守护者', 40:'李白 凤求凰',
    41:'安琪拉 心灵骇客', 42:'鲁班七号 电玩小子', 43:'百里守约 时之侦探', 44:'阿轲 时之千面',
    45:'百里玄策 时之狂牙', 47:'诸葛亮 黄金分割率', 48:'八神庵', 52:'李小龙', 53:'迪迦', 54:'赛罗',
    63:'朵莉亚 海都明星', 72:'铠 银白咏叹调', 75:'亚瑟 心灵战警', 77:'草薙京', 79:'孙悟空 全息碎影',
    80:'孙尚香 时之恋人', 81:'刘备 时之恋人', 82:'虞姬 云霓雀翎', 83:'妲己 时之彼端',
    87:'夏侯惇 无限飓风号', 89:'云缨', 90:'孙策 末日机甲', 91:'孙尚香 末日机甲', 92:'吕布 末日机甲',
    94:'公孙离 祈雪灵祝', 95:'吕布 御风骁将', 96:'孙膑 天狼运算者', 97:'上官婉儿 天狼绘梦者',
    100:'西施', 102:'武则天', 111:'盘古', 112:'女娲', 114:'孙尚香', 115:'瑶'
}
VARIANTS = {
    '10_10':'凤求凰','10_21':'千年之狐','114_10':'时之恋人','114_12':'末日机甲','114_20':'蔷薇恋人',
    '16_10':'无尽星芒','16_20':'如梦令','18_20':'曙光守护者','18_22':'青龙志',
    '19_20':'天狼绘梦者','23_20':'水晶猎龙者','23_22':'瑞麟志','36_02':'全息碎影',
    '36_10':'齐天大圣','36_21':'美猴王'
}
PART=re.compile(r'^(\d{1,3})_([a-z0-9-]+)_(?:top|bottom|face|hair|accessory|body|weapon|effect)\d*_show\.fbx$',re.I)
ASSET=('.fbx','.tga','.png','.exr','.jpg','.jpeg','.psd','.hdr','.dds','.tif','.tiff','.asset','.bmp','.cubemap','.texture','.ress')
BRBASE={10:'libai',114:'sunshangxiang',16:'houyi',18:'kai',19:'shangguanwaner',23:'huamulan',36:'sunwukong'}
def need(ok,msg='索引范围无效'):
    if not ok:
        raise ValueError(msg)

def records(buf, wanted=None):
    """Walk only referenced pages. Older shards can have gaps and unused records."""
    def read(fmt, offset):
        return struct.unpack_from('<'+fmt,buf,offset)
    need(buf[:8]==b'\x01\0\0\x02\x01\x02\x03\x04','未知的资源包版本')
    pages=[]
    for start in {read('i',i)[0] for i in (48,56,64)}:
        if start<=0:continue
        capacity,count=read('II',start)
        need(count<=capacity and start+24+24*count<=len(buf))
        for i in range(count):
            pages.extend(read('iii',start+24+i*24))
    seen=set()
    offsets=[]
    while pages:
        pos=pages.pop()
        if pos<=0 or pos in seen:continue
        seen.add(pos)
        nxt,count,typ=read('iHH',pos+4088)
        need(count<=510 and typ in (0,2,3))
        pages.append(nxt)
        (pages if typ==2 else offsets).extend(read(f'{count}i',pos+2040))
    seen.clear()
    while offsets:
        pos=offsets.pop()
        if pos<=0 or pos in seen:continue
        seen.add(pos)
        x,nxt,n,_,_,ks,vs=read('iiIIIII',pos)
        offsets.append(nxt)
        value=pos+28
        keypos=(value+vs+3)&~3
        need(x==pos and ks in (8,16) and keypos+ks<=pos+n<=len(buf))
        key=read('QII' if ks==16 else 'Q',keypos)
        if wanted is None or key[0] in wanted:
            yield key,buf[value:value+vs]

def index(path):
    with path.open('rb') as f, mmap.mmap(f.fileno(),0,access=mmap.ACCESS_READ) as buf:
        for key,v in records(buf):
            if len(key)!=1 or len(v)<52:continue
            k,=struct.unpack_from('<Q',v,8)
            n,=struct.unpack_from('<I',v,24)
            offset=(28+n+3)&~3
            if k!=key[0] or n>2048 or offset+24>len(v):continue
            name=v[28:28+n].decode('utf8','replace').lower()
            size,shard=struct.unpack_from('<II',v,offset)
            if name.endswith(ASSET) or name.endswith('.prefab'):
                yield k,(name,size,shard)

def unroll(db,entries,warn):
    pieces=defaultdict(list)
    for shard in sorted({v[2] for v in entries.values()}):
        file=db.with_name(f'{db.stem}_{shard}.db')
        try:
            with file.open('rb') as f, mmap.mmap(f.fileno(),0,access=mmap.ACCESS_READ) as buf:
                for (key,main,sub),raw in records(buf,entries):
                    pieces[key].append((main,sub,raw))
        except Exception as exc:
            warn(file.name,str(exc))
    for key,(name,size,shard) in entries.items():
        try:
            need(key in pieces,'缺少分片数据')
            result=bytearray()
            for _,_,raw in sorted(pieces.pop(key)):
                method,=struct.unpack_from('<I',raw)
                if method==1:
                    length,=struct.unpack_from('<I',raw,4)
                    need(length<=16*1024*1024 and len(result)+length<=size,'异常的解压长度')
                    result.extend(lz4.block.decompress(raw[8:],uncompressed_size=length))
                elif method==0:
                    result.extend(raw[4:])
                else:
                    raise ValueError(f'未知压缩方式 {method}')
            need(len(result)==size,'分片长度与索引不符')
            yield key,name,bytes(result)
        except Exception as exc:
            warn(f'{db.stem}/{name}',str(exc))

def root_path(folder):
    folder=Path(folder)
    if folder.is_file():
        need(folder.suffix.lower()=='.db','请选择 .db 文件。')
        stem=re.sub(r'_\d+$','',folder.stem)
        main=folder.with_name(stem+'.db')
        need(main.is_file(),f'缺少同目录的索引文件 {main.name}，请将它和数据分片放在一起。')
        return main
    need(folder.is_dir(),'资源目录不存在，请选择完整资源包或 QtsVFSCache。')
    for candidate in (folder,folder/'QtsVFSCache',folder/'packages'):
        if any(candidate.glob('*/*.db')) or any(candidate.glob('*.db')):
            return candidate
    for candidate in folder.glob('**/QtsVFSCache'):
        return candidate/'packages' if (candidate/'packages').is_dir() else candidate
    raise ValueError('没有找到解压后的 QtsVFSCache，请选择完整资源目录。')

def scan(folder,warn):
    root=root_path(folder)
    all_dbs={}
    heroes=defaultdict(dict)
    files=[root] if root.is_file() else sorted([*root.glob('*.db'),*root.glob('*/*.db')])
    for file in files:
        if re.search(r'_\d+$',file.stem):continue
        if file.stem.endswith('-test') and (root/file.stem[:-5]).exists():continue
        try:
            entries=dict(index(file))
        except Exception as exc:
            if root.is_file():raise ValueError(f'{file.name} 无法读取索引：{exc}') from exc
            warn(file.name,str(exc))
            continue
        all_dbs[file]=entries
        for name,_,_ in entries.values():
            match=PART.fullmatch(name)
            if not match or 'commonpart' in name:continue
            prefix='_'.join(match.groups())
            heroes[prefix].setdefault(file,[]).append(name)
    rows=[]
    for prefix,hits in heroes.items():
        db=max(hits,key=lambda f:len(hits[f]))
        number,code=prefix.split('_',1)
        hero,*skin=LABELS.get(int(number),code).split()
        if '-br' in code or code.startswith('br'):
            skin=[VARIANTS.get(prefix.split('-')[0],code if '-' in code else '基础造型')+' · BR']
        elif '-' in code:
            skin=[code]
        portrait=''
        for foldername in ('training-halfbody','handbook','prebattle-fight','battle-hud-heads'):
            pic=root.parent/'original-local'/'resource2'/foldername/(number+'.png')
            if pic.is_file():
                portrait=str(pic)
                break
        rows.append(dict(hero=hero,skin=''.join(skin) or '基础造型',prefix=prefix,db=db.stem,
                         portrait=portrait,parts=sum(map(len,hits.values())),id=int(number)))
    rows.sort(key=lambda r:(r['id'],r['prefix']))
    if root.is_file():
        need(all_dbs.get(root),'这个索引里没有模型或贴图条目。请确认所选的是星之破晓资源包。')
        rows.insert(0,dict(hero='整个资源包',skin='全部模型与贴图',prefix='DB_'+root.stem,
                           db=root.stem,portrait='',parts=0,id=-1))
    return root,all_dbs,rows

def select(dbs,row,full,whole):
    if row['id']==-1:
        core=re.compile(r'^\d{1,7}_[a-z0-9-]+_(?:top|bottom|body|weapon|hair|face|accessory|effect)\d*_show\.fbx$')
        prefabs={n for entries in dbs.values() for n,_,_ in entries.values() if n.endswith('_show.prefab')}
        return dbs,core,sorted(prefabs)
    ident=str(row['id'])
    code=row['prefix'].split('_',1)[1]
    token=code.split('-')[-1]
    nickname=token
    if '-' in code:
        nickname=('br'+BRBASE.get(row['id'],token.removeprefix('br')) if '-br' in code else token)+'_'+code.split('-')[0]
    prefab_names=[nickname+'_show.prefab',token+'_show.prefab',nickname+'.prefab',token+'.prefab']
    if code.startswith('br') or '-br' in code:
        prefab_names.append('br'+BRBASE.get(row['id'],token.removeprefix('br'))+'_show.prefab')
    core=re.compile(rf'^{ident}(?:\d{{4}})?_{re.escape(code)}_(?:top|bottom|body|weapon|hair|face|accessory|effect)\d*_show\.fbx$')
    related=re.compile(rf'(^|_){ident}(?:\d{{4}})?_{re.escape(code)}(?:[_.@-]|$)|^91{int(ident):03d}\d\d_|^showhall_{ident}(?:stand|_)|^.*_{re.escape(token)}(?:_|\.|@)|^{re.escape(token)}[_.]')
    if ident=='83':
        related=re.compile(related.pattern+r'|(?:^|_)szdj_|(?:^|_)shizhidaji[_@.]')
    selected={}
    for db,entries in dbs.items():
        group={}
        for key,entry in entries.items():
            name=entry[0]
            if name.endswith('.prefab'):
                take=name in prefab_names
            elif name.endswith('.fbx'):
                take=core.match(name) or (full and ((whole and db.stem==row['db']) or related.search(name)))
            elif name.endswith('.asset'):
                take=full and (whole and db.stem==row['db'] or related.search(name))
            else:
                take=(full and whole and db.stem==row['db']) or (related.search(name) and (full or '_show' in name))
            if take:group[key]=entry
        if group:selected[db]=group
    return selected,core,prefab_names
