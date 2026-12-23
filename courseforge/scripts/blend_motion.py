"""Runs INSIDE Blender's Python, loaded by blend_extract.py. Never imported by the app.

Steps through an animated file one frame at a time and measures what moved: how
high a ball bounces and how fast it is going at the floor, whether it squashes
and keeps its volume, whether a body winds up and eases, how far a tail trails
behind, whether the student's name stays readable from their camera, and what is
in the video editor.

It reports numbers and never judges them. courseforge/motion.py decides what a
number is worth. A file with nothing animated and no edit returns None, so
modeling submissions cost nothing and read exactly as they did before.
"""
import math
import time

import bpy
import numpy as np
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Vector

VERSION = 1
MAX_FRAMES = 1500
MAX_NODES = 400                 # objects followed frame by frame
MAX_DEFORMING = 12              # meshes re-read every frame; the rest are rigid
MAX_VERTS = 200000
MAX_REPORTED = 6
MOVING_TYPES = {"MESH", "CURVE", "SURFACE", "META", "EMPTY", "ARMATURE"}
DEFORMERS = {"ARMATURE", "CAST", "CLOTH", "CORRECTIVE_SMOOTH", "CURVE", "DISPLACE",
             "HOOK", "LAPLACIANDEFORM", "LATTICE", "MESH_DEFORM", "NODES",
             "SHRINKWRAP", "SIMPLE_DEFORM", "SMOOTH", "SOFT_BODY", "SURFACE_DEFORM",
             "WARP", "WAVE"}


# ------------------------------------------------------------- what is animated
def curves_of(action, slot=None):
    """An action's F-Curves on the old and the layered API, one slot's if given."""
    found = []
    for layer in getattr(action, "layers", None) or []:
        for strip in getattr(layer, "strips", None) or []:
            for bag in getattr(strip, "channelbags", None) or []:
                if slot is None or getattr(bag, "slot_handle", None) == slot.handle:
                    found.extend(getattr(bag, "fcurves", None) or [])
    return found or list(getattr(action, "fcurves", None) or [])


def keyed_curves(owner):
    """F-Curves on one data-block, from its action and from the NLA."""
    data = getattr(owner, "animation_data", None)
    if not data:
        return []
    found = []
    if data.action:
        found += curves_of(data.action, getattr(data, "action_slot", None))
    for track in data.nla_tracks:
        for strip in track.strips:
            if strip.action:
                found += curves_of(strip.action, getattr(strip, "action_slot", None))
    return found


def shape_keys(obj):
    return getattr(obj.data, "shape_keys", None) if obj.data else None


def animated_directly(obj):
    data = obj.animation_data
    keys = shape_keys(obj)
    return bool(keyed_curves(obj) or (data and data.drivers) or obj.constraints
                or getattr(obj, "rigid_body", None)
                or (keys and (keyed_curves(keys)
                              or (keys.animation_data and keys.animation_data.drivers)))
                or any(m.type in DEFORMERS for m in obj.modifiers))


def follows(obj, animated):
    while obj:
        if obj.name in animated:
            return True
        obj = obj.parent
    return False


# --------------------------------------------------------------------- sampling
def outline(points):
    """The points that can ever be the lowest or widest, however it turns."""
    if len(points) <= 1500:
        return points
    i = np.arange(400) + 0.5
    tilt, spin = np.arccos(1 - 2 * i / 400), math.pi * (1 + 5 ** 0.5) * i
    ways = np.stack([np.cos(spin) * np.sin(tilt), np.sin(spin) * np.sin(tilt),
                     np.cos(tilt)], 1)
    return points[np.unique(np.argmax(points @ ways.T, axis=0))]


def read_mesh(evaluated):
    """(vertex positions, volume) of a mesh in its own space."""
    mesh = evaluated.to_mesh()
    try:
        n = len(mesh.vertices)
        if not n or n > MAX_VERTS:
            return None
        co = np.empty(n * 3, np.float32)
        mesh.vertices.foreach_get("co", co)
        co = co.reshape(-1, 3).astype(float)
        mesh.calc_loop_triangles()
        tri = np.empty(len(mesh.loop_triangles) * 3, np.int32)
        mesh.loop_triangles.foreach_get("vertices", tri)
        a, b, c = (co[tri.reshape(-1, 3)[:, k]] for k in range(3))
        return co, abs(float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6))
    finally:
        evaluated.to_mesh_clear()


def add_mesh_frame(node, points, volume, world):
    turn = world[:3, :3]
    placed = points @ turn.T + world[:3, 3]
    lo, hi = placed.min(0), placed.max(0)
    node["vol"].append(volume * abs(float(np.linalg.det(turn))))
    node["low"].append(float(lo[2]))
    node["box"].append(hi - lo)
    node["mid"].append((hi + lo) / 2)


def height_unsquashed(points, worlds):
    """How tall a rigid mesh would be each frame from its turning alone.

    A box that tumbles is taller on its corner. That is not a stretch, so the
    turn is split from the scaling and only the scaling is left to count.
    """
    left, scale, right = np.linalg.svd(np.array(worlds)[:, :3, :3])
    turn = left @ right
    stretch = np.transpose(right, (0, 2, 1)) @ (scale[:, :, None] * right)
    placed = (turn @ np.median(stretch, axis=0))[:, 2, :] @ points.T
    return np.ptp(placed, axis=1)


def text_view(scene, camera, evaluated):
    """(readable, height as a share of the picture) for one text this frame."""
    if not camera or evaluated.hide_render:
        return False, 0.0
    world = evaluated.matrix_world
    seen = [world_to_camera_view(scene, camera, world @ Vector(c))
            for c in evaluated.bound_box]
    inside = all(-0.01 <= p.x <= 1.01 and -0.01 <= p.y <= 1.01 and p.z > 0 for p in seen)
    tall = max(p.y for p in seen) - min(p.y for p in seen)
    face = (world.to_3x3() @ Vector((0, 0, 1))).normalized()
    to_camera = (camera.matrix_world.translation - world.translation).normalized()
    return inside and abs(face.dot(to_camera)) > 0.3, float(tall)


def sample(scene, frames, deadline):
    """Every moving thing's place, turn and shape on each frame.

    Returns (nodes, texts, frames read). Fewer frames than asked for means the
    time ran out, and nothing measured from them should be trusted.
    """
    objects = list(scene.objects)
    animated = {o.name for o in objects if animated_directly(o)}
    moving = [o for o in objects if o.type in MOVING_TYPES and follows(o, animated)][:MAX_NODES]
    words = [o for o in objects if o.type == "FONT"][:20]
    nodes, rigid, texts, deforming = {}, {}, {}, set()
    for obj in moving:
        if obj.type == "MESH" and len(deforming) < MAX_DEFORMING and (
                shape_keys(obj) or any(m.type in DEFORMERS for m in obj.modifiers)):
            deforming.add(obj.name)
    done = 0
    for frame in frames:
        if time.time() > deadline:
            break
        scene.frame_set(frame)
        graph = bpy.context.evaluated_depsgraph_get()
        for obj in moving:
            ev = obj.evaluated_get(graph)
            matrix = ev.matrix_world
            node = nodes.setdefault(obj.name, {
                "type": obj.type, "parent": obj.parent.name if obj.parent else None,
                "loc": [], "rot": [], "vol": [], "low": [], "box": [], "mid": [],
                "world": []})
            node["loc"].append(matrix.translation[:])
            node["rot"].append(matrix.to_quaternion())
            if obj.type == "MESH":
                world = np.array(matrix)
                if obj.name in deforming:
                    got = read_mesh(ev)
                else:
                    if obj.name not in rigid:
                        got = read_mesh(ev)
                        rigid[obj.name] = (outline(got[0]), got[1]) if got else None
                    got = rigid[obj.name]
                if got:
                    add_mesh_frame(node, got[0], got[1], world)
                    node["world"].append(world)
            elif obj.type == "ARMATURE":
                for bone in ev.pose.bones:
                    joint = nodes.setdefault("%s/%s" % (obj.name, bone.name), {
                        "type": "BONE", "loc": [], "rot": [], "tip": [],
                        "parent": ("%s/%s" % (obj.name, bone.parent.name)
                                   if bone.parent else obj.name)})
                    placed = matrix @ bone.matrix
                    joint["loc"].append(placed.translation[:])
                    joint["rot"].append(placed.to_quaternion())
                    joint["tip"].append((matrix @ bone.tail)[:])
        for obj in words:
            texts.setdefault(obj.name, {"says": obj.data.body, "seen": []})["seen"].append(
                text_view(scene, scene.camera, obj.evaluated_get(graph)))
        done += 1
    # A mesh that could not be read on some frame has no usable shape at all.
    for name, node in nodes.items():
        if node.get("vol") is not None and len(node["vol"]) != done:
            node["vol"], node["low"], node["box"], node["mid"] = [], [], [], []
        elif node.get("box") and rigid.get(name):
            node["still"] = height_unsquashed(rigid[name][0], node["world"])
        node.pop("world", None)
    return nodes, texts, done


# ----------------------------------------------------------- reading the motion
def size_of(node):
    return float(np.median(np.array(node["box"])[:, 2])) if node.get("box") else 1.0


def floor_under(points):
    """Top of a still, flat mesh lying under every landing, or None."""
    best = None
    for obj in bpy.context.scene.objects:
        if obj.type != "MESH" or obj.parent or keyed_curves(obj):
            continue
        box = np.array([(obj.matrix_world @ Vector(c))[:] for c in obj.bound_box])
        lo, hi = box.min(0), box.max(0)
        flat = hi[2] - lo[2] < 0.25 * min(hi[0] - lo[0], hi[1] - lo[1])
        if flat and all(lo[0] <= p[0] <= hi[0] and lo[1] <= p[1] <= hi[1] for p in points):
            best = float(hi[2]) if best is None else max(best, float(hi[2]))
    return best


def bounces(frames, node):
    """Each fall from a high point to a landing.

    Follows the object's own origin, not its lowest point, so a squash can
    neither hide a landing nor invent one.
    """
    if not node.get("box"):
        return None
    path, size = np.array(node["loc"]), size_of(node)
    if np.ptp(path[:, 2]) < 0.05 * size:        # skinned to a rig: the object stays put
        path = np.array(node["mid"])
    z = path[:, 2]
    height = float(np.ptp(z))
    if height < 0.05 * size:
        return None
    lows = [i for i in range(1, len(z) - 1)
            if z[i] < z[i - 1] - 1e-5 * size and z[i] <= z[i + 1] + 1e-5 * size]
    if not lows:
        return None
    floor = min(z[i] for i in lows)
    falls, landings, start = [], [], 0
    for end in (i for i in lows if z[i] - floor <= 0.12 * height):
        top = start + int(np.argmax(z[start:end + 1]))
        drop = float(z[top] - z[end])
        if drop >= 0.02 * height and end - top >= 2:
            speed = np.abs(np.diff(z[top:end + 1]))
            a, b = path[top], path[end]
            line = b - a
            length = float(np.linalg.norm(line))
            bend = max(np.linalg.norm(np.cross(line, p - a)) for p in path[top:end + 1])
            falls.append({
                "top_frame": frames[top], "floor_frame": frames[end],
                "height": round(drop, 2),
                "speed_leaving_top": round(float(speed[0] / speed.max()), 2),
                "speed_at_floor": round(float(speed[-1] / speed.max()), 2),
                "bend": round(float(bend) / length ** 2, 3)})
            landings.append(end)
        start = end
    if not falls:
        return None
    ground = floor_under([path[i] for i in landings])
    if ground is None:
        ground = min(node["low"][i] for i in landings)
    return {"falls": falls,
            "gap_at_landings": [round(float(node["low"][i] - ground) / size, 2)
                                for i in landings]}


def shape(frames, node, bounce):
    """How the object stretches and squashes, 1.0 being its usual height."""
    if not node.get("box"):
        return None
    volume = np.array(node["vol"])
    tall = np.array(node["box"])[:, 2]
    if node.get("still") is not None and node["still"].min() > 0:
        tall = tall / node["still"]
    if np.median(tall) <= 0:
        return None
    tall = tall / float(np.median(tall))
    usual = float(np.median(volume))
    out = {"shortest": round(float(tall.min()), 2), "tallest": round(float(tall.max()), 2)}
    if bounce:
        out["landings"] = []
        for fall in bounce["falls"]:
            top = frames.index(fall["top_frame"])
            end = frames.index(fall["floor_frame"])
            flat = end + int(np.argmin(tall[end:end + 4]))
            out["landings"].append({
                "frame": frames[end],
                "height_at_top": round(float(tall[top]), 2),
                "tallest_in_fall": round(float(tall[top:end + 1].max()), 2),
                "shortest": round(float(tall[flat]), 2),
                "volume": round(float(volume[flat] / usual), 2) if usual > 0 else None})
    elif out["shortest"] > 0.98 and out["tallest"] < 1.02:
        return None
    return out


def stretches(mask):
    out, start = [], None
    for i, on in enumerate(list(mask) + [False]):
        if on and start is None:
            start = i
        elif not on and start is not None:
            out.append((start, i - 1))
            start = None
    return out


def travel(frames, node):
    """The biggest move in one direction, and how it starts and stops."""
    path = np.array(node["loc"])
    span = np.ptp(path, axis=0)
    small = 0.05 * size_of(node)
    axis = int(np.argmax(span[:2])) if span[:2].max() > small else 2
    x = path[:, axis]
    distance = float(np.ptp(x))
    if distance < small or distance <= 0:
        return None, None
    step = np.diff(x)
    going = np.abs(step) > 0.0005 * distance
    legs = sorted((a, b + 1, float(x[b + 1] - x[a])) for way in (1, -1)
                  for a, b in stretches(going & (np.sign(step) == way)))
    if not legs:
        return None, None
    start, stop, moved = max(legs, key=lambda leg: abs(leg[2]))
    speed = np.abs(np.diff(x[start:stop + 1]))
    ends = max(1, round(len(speed) * 0.12))
    back = [leg for leg in legs if leg[1] <= start + 1 and leg[2] * moved < 0
            and abs(leg[2]) > 0.005 * abs(moved)]
    out = {"axis": "XYZ"[axis], "main_move": [frames[start], frames[stop]],
           "distance": round(abs(moved), 2),
           "start_speed": round(float(speed[:ends].mean() / speed.max()), 2),
           "stop_speed": round(float(speed[-ends:].mean() / speed.max()), 2)}
    if back:
        out["backward_first"] = {"frames": [frames[back[-1][0]], frames[back[-1][1]]],
                                 "share_of_main_move": round(abs(back[-1][2] / moved), 3)}
    # A lean or a crouch before the move is a wind-up too, just not a backward one.
    turned = max(math.degrees(node["rot"][0].rotation_difference(q).angle)
                 for q in node["rot"][:start + 1])
    tall = np.array(node["box"])[:start + 1, 2] if node.get("box") else np.ones(1)
    out["other_windup"] = bool(min(turned, 360 - turned) > 3
                               or np.ptp(tall) > 0.03 * max(size_of(node), 1e-9))
    return out, (axis, start, stop, float(np.sign(moved)))


def turning(nodes, name):
    """How far one part turns against its parent, in degrees, frame by frame."""
    parent, own = nodes[nodes[name]["parent"]]["rot"], nodes[name]["rot"]
    turn = [p.inverted() @ q for p, q in zip(parent, own)]
    first = turn[0].inverted()
    rows = np.array([(first @ q).to_exponential_map()[:] for q in turn])
    main = np.linalg.svd(rows - rows.mean(0), full_matrices=False)[2][0]
    return np.degrees(rows @ main)


def followers(nodes, root, fps, axis, start, stop, way):
    """The chain of parts hanging off a body: how late each is, how it settles."""
    children = {}
    for name, node in nodes.items():
        children.setdefault(node.get("parent"), []).append(name)

    def chains(name, depth=0):
        below = children.get(name) or []
        if not below or depth > 40:
            return [[]]
        return [[kid] + rest for kid in below for rest in chains(kid, depth + 1)]

    best = None
    for chain in chains(root)[:60]:
        parts = [n for n in chain if nodes[n]["type"] in ("MESH", "BONE", "EMPTY")]
        parts = [n for n in parts if nodes[n]["parent"] in nodes]
        swings = [(n, turning(nodes, n)) for n in parts]
        while swings and np.ptp(swings[0][1]) < 1:      # rides along, doesn't swing
            swings.pop(0)
        swings = [s for s in swings if np.ptp(s[1]) >= 1]
        total = sum(float(np.ptp(s[1])) for s in swings)
        if swings and (best is None or (len(swings), total) > best[0]):
            best = ((len(swings), total), swings)
    if best is None:
        return None
    names = [n for n, _t in best[1]]
    turns = [t for _n, t in best[1]]
    for i in range(1, len(turns)):
        if np.dot(turns[i], turns[i - 1]) < 0:
            turns[i] = -turns[i]
    reach = max(4, min(round(fps / 2), len(turns[0]) // 3))

    def lag(before, after):
        def match(k):
            a = before[max(0, -k):len(before) - max(0, k)]
            b = after[max(0, k):len(after) - max(0, -k)]
            return np.corrcoef(a, b)[0, 1] if np.ptp(a) > 0.5 and np.ptp(b) > 0.5 else -9
        return int(max(range(-reach, reach + 1), key=match))

    last = nodes[names[-1]]
    tip = np.array(last.get("tip") or last.get("mid") or last["loc"])
    away = (tip - np.array(nodes[root]["loc"]))[:, axis] * way
    away = away - away[0]
    move, after = away[start:stop + 1], away[stop:]
    unit = max(float(np.linalg.norm(tip[0] - np.array(nodes[root]["loc"][0]))), 1e-9)
    spread = max(1e-9, float(np.ptp(away)))
    swung = sum(1 for i in range(1, len(after) - 1)
                if (after[i] - after[i - 1]) * (after[i + 1] - after[i]) < 0
                and abs(after[i]) > 0.03 * spread)
    still = np.abs(np.diff(after)) < 0.004 * spread
    end = len(still)
    while end > 0 and still[end - 1]:
        end -= 1
    return {"parts": names,
            "swing_degrees": [round(float(np.ptp(t)), 1) for t in turns],
            "frames_later_than_the_one_before": [lag(turns[i - 1], turns[i])
                                                 for i in range(1, len(turns))],
            # Shares of the tail's own length, so a small scene reads the same.
            "farthest_behind": round(float(-move.min()) / unit, 2),
            "farthest_ahead": round(float(move.max()) / unit, 2),
            "past_the_body_after_stop": round(float(after.max()) / unit, 2),
            "swings_after_stop": int(swung),
            "frames_moving_after_stop": int(end),
            "settled_by_end": bool(end < len(still))}


def key_report(obj, sampled):
    curves = keyed_curves(obj) + (keyed_curves(shape_keys(obj)) if shape_keys(obj) else [])
    if not curves:
        return None
    frames = sorted({round(p.co.x) for c in curves for p in c.keyframe_points})
    span = frames[-1] - frames[0] + 1 if frames else 0
    return {"channels": len(curves), "count": len(frames),
            "frames": frames[:24],
            "easing": sorted({p.interpolation for c in curves for p in c.keyframe_points}),
            "every_frame": len(frames) >= 24 and len(frames) >= 0.8 * min(span, sampled)}


# ------------------------------------------------------------------ video editor
def edit_report():
    """The video editor's strips, from whichever scene holds the edit."""
    best = None
    for scene in bpy.data.scenes:
        editor = scene.sequence_editor
        if not editor:
            continue
        strips = editor.strips_all if hasattr(editor, "strips_all") else editor.sequences_all
        rows = []
        for s in strips:
            row = {"name": s.name, "type": s.type, "start": int(s.frame_final_start),
                   "end": int(s.frame_final_end)}
            if s.type == "TEXT":
                row["says"] = (s.text or "")[:300]
            path = getattr(s, "filepath", "") or getattr(getattr(s, "sound", None),
                                                         "filepath", "")
            if s.type in ("MOVIE", "SOUND") and path:
                row["file"] = path.replace("\\", "/").split("/")[-1]
            if s.mute:
                row["muted"] = True
            rows.append(row)
        rows.sort(key=lambda r: (r["start"], r["type"]))
        if rows and (best is None or len(rows) > len(best["strips"])):
            fps = scene.render.fps / scene.render.fps_base
            best = {"scene": scene.name, "fps": round(fps, 2),
                    "seconds": round((scene.frame_end - scene.frame_start + 1) / fps, 2),
                    "strips": rows[:80]}
    return best


# --------------------------------------------------------------------- the whole
def view_settings(scene):
    """What the student set, taken before hardening and the previews change it."""
    r, im = scene.render, scene.render.image_settings
    return {"camera": scene.camera, "size": (r.resolution_x, r.resolution_y),
            "edit": edit_report(),
            "output": im.file_format + (" " + r.ffmpeg.format
                                        if im.file_format == "FFMPEG" else "")}


def measure(view, budget_s=30.0):
    """Everything above for the open file, or None when nothing is animated."""
    scene = bpy.context.scene
    scene.camera = view["camera"]
    scene.render.resolution_x, scene.render.resolution_y = view["size"]
    edit = view["edit"]
    keyed = any(keyed_curves(o) or (shape_keys(o) and keyed_curves(shape_keys(o)))
                for o in scene.objects)
    simulated = bool(scene.rigidbody_world)
    fps = scene.render.fps / scene.render.fps_base
    first, last = scene.frame_start, scene.frame_end
    out = {"version": VERSION, "fps": round(fps, 2), "frames": [first, last],
           "seconds": round((last - first + 1) / fps, 2), "output": view["output"],
           "camera": bool(view["camera"]), "objects": {}, "text": []}
    if edit:
        out["edit"] = edit
    if not keyed and not simulated:
        return out if edit else None

    wanted = list(range(first, min(last, first + MAX_FRAMES - 1) + 1))
    nodes, texts, done = sample(scene, wanted, time.time() + budget_s)
    if done < len(wanted):
        out["unmeasured"] = ("the scene is too heavy to step through: %d of %d frames "
                             "read in %d seconds" % (done, len(wanted), budget_s))
        return out
    if done < 3:
        out["unmeasured"] = "the frame range is only %d frame(s) long" % done
        return out

    for name, text in texts.items():
        tall = [h for ok, h in text["seen"] if ok]
        out["text"].append({"name": name, "says": text["says"][:300],
                            "frames_readable": len(tall), "frames": done,
                            "height": round(float(np.median(tall)), 3) if tall else 0.0})

    found, moved = {}, first
    for name, node in nodes.items():
        path = np.array(node.get("mid") or node["loc"])
        steps = np.linalg.norm(np.diff(path, axis=0), axis=1)
        shifting = np.nonzero(steps > 5e-4 * max(size_of(node), 1e-9))[0]
        if len(shifting):
            moved = max(moved, wanted[int(shifting[-1]) + 1])
        row = {}
        hops = bounces(wanted, node) if node["type"] == "MESH" else None
        if hops:
            row["bounces"] = hops
        look = shape(wanted, node, hops) if node["type"] == "MESH" else None
        if look:
            row["shape"] = look
        own = node["type"] != "BONE" or nodes[node["parent"]]["type"] == "ARMATURE"
        if own:
            trip, how = travel(wanted, node)
            if trip:
                row["travel"] = trip
                tail = followers(nodes, name, fps, *how)
                if tail:
                    row["followers"] = tail
        if row:
            found[name] = row

    def above(name):
        while nodes.get(name, {}).get("parent") in nodes:
            name = nodes[name]["parent"]
            yield name

    # What a part does only because its parent does it is the parent's motion:
    # a tail segment that dips as it swings has not landed on anything.
    carried = 0
    for name, row in found.items():
        up = [p for p in above(name) if p in found]
        if any(nodes[p]["type"] == "MESH" for p in up):
            row.pop("bounces", None)
            (row.get("shape") or {}).pop("landings", None)
        if any("travel" in found[p] for p in up) and not (
                "followers" in row and not any("followers" in found[p] for p in up)):
            row.pop("travel", None)
            row.pop("followers", None)
        obj = bpy.data.objects.get(name)
        if obj and obj.hide_render and not any(
                c.data_path == "hide_render" for c in keyed_curves(obj)):
            row.pop("bounces", None)        # a practice ball left in, switched off
            row.pop("shape", None)
        keys = key_report(obj, done) if obj else None
        body = getattr(obj, "rigid_body", None)
        if keys:
            row["keys"] = keys
        elif body and body.type == "ACTIVE" and not body.kinematic:
            row["physics"] = True
        elif nodes[name]["type"] != "BONE" and nodes[name]["parent"] in nodes and not (
                {"bounces", "followers"} & set(row)):
            carried += "travel" in row
            row.pop("travel", None)
        if row.get("shape") and "landings" not in row["shape"] and (
                row["shape"]["shortest"] > 0.98 and row["shape"]["tallest"] < 1.02):
            row.pop("shape")

    def weight(item):
        row = item[1]
        return (-("bounces" in row) - ("followers" in row),
                -(row.get("travel") or {}).get("distance", 0))
    ranked = sorted(((n, r) for n, r in found.items()
                     if set(r) - {"keys", "physics"}), key=weight)
    out["objects"] = dict(ranked[:MAX_REPORTED])
    out["objects_omitted"] = max(0, len(ranked) - MAX_REPORTED)
    out["carried"] = carried
    out["last_motion_frame"] = moved
    return out
