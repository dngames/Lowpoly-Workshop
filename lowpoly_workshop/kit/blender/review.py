"""Review the ACTUAL exported GLBs, including underside and configurable close-ups."""
import sys,os,re,hashlib
from socket import gethostname
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[3]))
import bpy,numpy as np
from lowpoly_workshop.kit.asset import Asset
from lowpoly_workshop.kit.blender.build import clear,world_matrices,to_b
from lowpoly_workshop.kit.blender.render import setup,aim
from lowpoly_workshop.kit.atomic import replacing, write_json
from lowpoly_workshop.kit.mesh import triangles
from lowpoly_workshop.kit import review_cache
from lowpoly_workshop.quality import topology,uv_diagnostics
VIEWS={'front':(0,5),'back':(180,5),'side':(-90,5),'quarter':(38,20),'top':(0,85),'below':(25,-65)}
def slug(s):return re.sub(r'[^a-zA-Z0-9_-]','_',str(s))
def points(objects):
    return np.array([o.matrix_world@v.co for o in objects if o.type=='MESH' for v in o.data.vertices])


def mesh_key(mesh):
    digest = hashlib.sha256()
    for collection, name, size, dtype in (
        (mesh.vertices, "co", 3, np.float32),
        (mesh.loops, "vertex_index", 1, np.int32),
        (mesh.polygons, "loop_total", 1, np.int32),
        (mesh.polygons, "use_smooth", 1, np.bool_),
        (mesh.corner_normals, "vector", 3, np.float32),
    ):
        array = np.empty(len(collection) * size, dtype)
        collection.foreach_get(name, array)
        digest.update(len(array).to_bytes(8, "little"))
        digest.update(array.tobytes())
    return digest.hexdigest()


def main():
    folder, *args = sys.argv[sys.argv.index('--') + 1:]
    a = Asset(folder)
    cfg = a.spec.get('review', {})
    shots = []
    reused = 0
    index = a.out('review', 'index.json')
    cacheable = setup.__module__ == 'lowpoly_workshop.kit.blender.render'
    previous = review_cache.load(index) if cacheable and '--force' not in args else {}
    engine_key = review_cache.key(
        gethostname(), sys.platform, bpy.app.build_hash.decode(),
        *(hashlib.sha256(Path(path).read_bytes()).hexdigest()
          for path in (__file__, sys.modules[setup.__module__].__file__)),
    )
    from lowpoly_workshop.features import regions as feature_regions, enabled
    from lowpoly_workshop.runner import fingerprint
    from lowpoly_workshop.approval import export_hashes
    source_key=fingerprint(a.dir);exports=export_hashes(a.dir)
    whole_views=list(cfg.get('views',list(VIEWS)))
    whole_modes=list(cfg.get('modes',['textured','plain','checker']))
    if enabled(a.spec):
        whole_views=list(dict.fromkeys(whole_views+['front','side','quarter','below','back']))
        whole_modes=list(dict.fromkeys(whole_modes+['plain','textured']))
    for output in a.outputs():
        clear();src=a.path(output['file']);bpy.ops.import_scene.gltf(filepath=src)
        objs={o.name:o for o in bpy.context.scene.objects}
        for imported in objs.values():imported.animation_data_clear()
        meshes=[o for o in objs.values() if o.type=='MESH']
        supported_scene = cacheable and all(o.type in ('MESH', 'EMPTY') for o in objs.values())
        supported_scene = supported_scene and not any(o.modifiers or o.data.shape_keys for o in meshes)
        geometry_keys = {o.name: mesh_key(o.data) for o in meshes} if supported_scene else {}
        base={o.name:list(o.data.materials) for o in meshes}
        nodes=a.build(output.get('variant'),output.get('scale',1.));origin=nodes[output['origin']]['pivot'] if output.get('origin') else np.zeros(3)
        sc=bpy.context.scene;cam,sun=setup(sc);sc.render.use_freestyle=False
        sc.eevee.taa_render_samples=int(os.environ.get('LOWPOLY_RENDER_SAMPLES','16'))
        size=int(cfg.get('size',512));sc.render.resolution_x=size;sc.render.resolution_y=size;sc.render.resolution_percentage=100
        plain=bpy.data.materials.new('Review clay');plain.diffuse_color=(.55,.65,.7,1)
        gloss = bpy.data.materials.new('Review gloss')
        gloss.use_nodes = True
        gloss_shader = gloss.node_tree.nodes['Principled BSDF']
        gloss_shader.inputs['Base Color'].default_value = plain.diffuse_color
        gloss_shader.inputs['Roughness'].default_value = .24
        wire=bpy.data.materials.new('Review edges');wire.diffuse_color=(.04,.06,.08,1)
        checker=bpy.data.materials.new('UV checker');checker.use_nodes=True;nt=checker.node_tree
        tex=nt.nodes.new('ShaderNodeTexChecker');tex.inputs['Scale'].default_value=16
        uv=nt.nodes.new('ShaderNodeTexCoord');nt.links.new(uv.outputs['UV'],tex.inputs['Vector']);nt.links.new(tex.outputs['Color'],nt.nodes['Principled BSDF'].inputs['Base Color'])
        review_materials = {'plain': plain, 'checker': checker, 'wireframe': wire, 'gloss': gloss}
        regions=[dict(name='whole',nodes=list(objs),views=whole_views,modes=whole_modes)] + list(cfg.get('regions',[])) + feature_regions(a.spec,output['file'])
        # Suspect source regions get an exported-mesh close-up automatically.
        suspect=set(i.get('node') for i in uv_diagnostics(nodes,a.gen.ATLAS) if i.get('node'))
        for name,nd in nodes.items():
            if not nd['faces']:continue
            t=topology(triangles({name:nd})[0])
            if t['degenerate'] or t['duplicates'] or t['nonmanifold_edges']:suspect.add(name)
        regions.extend(dict(name='diagnostic-'+n,nodes=[n],views=['quarter','below']) for n in sorted(suspect))
        for pose_name,pose in {'rest':{},**a.spec.get('poses',{})}.items():
            W=world_matrices(nodes,pose,origin)
            for name in nodes:
                if name in objs:
                    objs[name].matrix_world=to_b(W[name])
                    bpy.context.view_layer.update()
            bpy.context.view_layer.update()
            pose_hash = hashlib.sha256(np.round(points(meshes), 6).tobytes()).hexdigest()
            transformed = {o.name: [list(row) for row in o.matrix_world] for o in meshes}
            for region in regions:
                if region.get('poses') and pose_name not in region['poses']:continue
                if region.get('feature_id') and any(n not in objs for n in region['nodes']):
                    raise ValueError('Feature nodes missing from exported GLB: '+region['name'])
                chosen=[objs[n] for n in region.get('nodes',[]) if n in objs]
                if region.get('bounds'):
                    bounds=np.array(region['bounds'],float);lo,hi=bounds
                    target=(lo+hi)/2;span=float(max(hi-lo))
                else:
                    p=points(chosen)
                    if not len(p):
                        if region.get('feature_id'):raise ValueError('Feature needs at least one exported mesh for framing: '+region['name'])
                        continue
                    # Convert Blender (+Z up) bounds back to glTF (+Y up).
                    q=p@np.array([[1,0,0],[0,0,1],[0,-1,0]]).T
                    lo,hi=q.min(0),q.max(0);target=(lo+hi)/2;span=float(max(hi-lo))
                if span<=0:continue
                for o in meshes:o.hide_render=bool(region.get('isolate',False) and o not in chosen)
                visible = [(o.name, geometry_keys.get(o.name), transformed[o.name])
                           for o in meshes if not o.hide_render]
                framing = review_cache.key(engine_key, sc.render.engine, sc.eevee.taa_render_samples,
                                           size, target.tolist(), span, region.get('margin', 1.3), visible)
                for mode in region.get('modes',cfg.get('modes',['textured','plain','checker'])):
                    if mode != 'textured' and mode not in review_materials:
                        raise ValueError('Unknown review mode ' + mode)
                    mods=[]
                    for o in meshes:
                        o.data.materials.clear()
                        materials = base[o.name] if mode == 'textured' else [review_materials[mode]]
                        for material in materials:
                            o.data.materials.append(material)
                        if mode=='wireframe':
                            mod=o.modifiers.new('Review wireframe','WIREFRAME');mod.thickness=span*.0015;mods.append((o,mod))
                    for view in region.get('views',cfg.get('views',list(VIEWS))):
                        az,el=VIEWS[view];aim(cam,sun,target,az,el,0,span*6+2)
                        cam.data.type='ORTHO';cam.data.ortho_scale=span*float(region.get('margin',1.3));cam.data.clip_start=.001;cam.data.clip_end=span*20+20
                        name='-'.join(map(slug,(Path(src).stem,pose_name,region['name'],mode,view)))+'.png'
                        dest = a.out('review', name)
                        relative = Path(dest).relative_to(a.dir).as_posix()
                        export_hash = exports[output['file']]
                        render_key = None
                        if supported_scene:
                            material_key = export_hash if mode in ('textured', 'checker') else None
                            render_key = review_cache.key(framing, az, el, mode, material_key)
                        digest = review_cache.reuse(previous, relative, render_key, dest)
                        if digest is None:
                            with replacing(dest) as temporary:
                                sc.render.filepath = temporary
                                bpy.ops.render.render(write_still=True)
                                digest = hashlib.sha256(Path(temporary).read_bytes()).hexdigest()
                        else:
                            reused += 1
                        shots.append(dict(feature_id=region.get('feature_id'),nodes=region.get('nodes',[]),image_sha256=digest,pose_geometry_sha256=pose_hash,file=relative,output=output['file'],pose=pose_name,region=region['name'],mode=mode,view=view,source='exported-model-render',sha256=export_hash,render_key=render_key))
                    for o,m in mods:o.modifiers.remove(m)
    if fingerprint(a.dir)!=source_key or export_hashes(a.dir)!=exports:
        raise ValueError('Source or exports changed during rendering; rerun review')
    write_json(index, dict(status='visual-review-pending',source=source_key,exports=exports,shots=shots), indent=2)
    print(f'REVIEW {len(shots)} exported-model images ({reused} reused, {len(shots) - reused} rendered)')
if __name__=='__main__':main()
