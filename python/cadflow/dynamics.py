"""Optional SI rigid-body solver; proxies are derived from each rebuilt B-rep."""
from __future__ import annotations

import math
from xml.etree import ElementTree as ET


def _vector(values):
    return ' '.join(map(str, values))


def trajectory(motion, drive, parts, samples):
    try:
        import mujoco as mj
    except ImportError as exc:
        raise RuntimeError('Install cadflow[dynamics] to run driven scenarios') from exc

    slide = motion.kind == 'slide'
    scale = 0.001 if slide else math.pi / 180
    steps = max(samples - 1, math.ceil(drive.seconds / 0.001))
    dt = drive.seconds / steps
    root = ET.Element('mujoco')
    ET.SubElement(root, 'compiler', angle='radian')
    ET.SubElement(root, 'option', timestep=str(dt), gravity=_vector(drive.gravity), integrator='implicitfast')
    world = ET.SubElement(root, 'worldbody')
    body = ET.SubElement(world, 'body')
    ET.SubElement(body, 'joint', type=motion.kind, axis=_vector(motion.axis),
                  pos=_vector(x / 1000 for x in motion.origin), limited='true',
                  range=_vector((0, motion.travel * scale)), damping=str(drive.damping),
                  solreflimit='0.004 1')
    from .collision_proxy import append_proxies
    metadata = append_proxies(root, body, world, parts, motion, drive)
    model = mj.MjModel.from_xml_string(ET.tostring(root, encoding='unicode'))
    data = mj.MjData(model)
    if metadata["proxies"][motion.part]["type"] == "compound":
        mj.mj_setTotalmass(model, drive.mass)
        mj.mj_setConst(model, data)
    data.qfrc_applied[0] = drive.effort
    frames = []
    indices = [round(i * steps / (samples - 1)) for i in range(samples)]
    for i in range(steps + 1):
        if i:
            mj.mj_step(model, data)
        if any(w.number for w in data.warning) or not all(map(math.isfinite, (data.qpos[0], data.qvel[0]))):
            raise RuntimeError('unstable MuJoCo trajectory')
        frames.append({'time_s': float(data.time), 'position': float(data.qpos[0]) / scale,
                       'speed': float(data.qvel[0]) / scale})
    backend = {'engine': 'mujoco', 'version': mj.__version__, 'step_s': dt,
               'verified_steps': steps + 1, **metadata}
    return frames, indices, backend


def simulate(motion, drive, parts, samples):
    """Return display frames. Scenario uses the full trajectory for acceptance."""
    frames, indices, backend = trajectory(motion, drive, parts, samples)
    return [frames[i] for i in indices], backend
