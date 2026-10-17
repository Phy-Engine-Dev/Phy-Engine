#!/usr/bin/env python3
"""Export the complete Tetris circuit and install its native PhysicsLab RNG."""

import argparse
from collections import Counter
from copy import deepcopy
import hashlib
import html
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import time
import uuid


PIN_COUNTS = {
    "Logic Input": 1, "Logic Output": 1, "No Gate": 2, "Yes Gate": 2,
    "And Gate": 3, "Or Gate": 3, "Nand Gate": 3, "Nor Gate": 3,
    "Xor Gate": 3, "Xnor Gate": 3, "Imp Gate": 3, "Nimp Gate": 3,
    "Half Adder": 4, "Full Adder": 5, "Half Subtractor": 4,
    "Full Subtractor": 5, "D Flipflop": 4, "JK Flipflop": 5,
    "Random Generator": 6, "Square Source": 2, "Ground Component": 1,
}
BIG_MODELS = {
    "Half Adder", "Full Adder", "Half Subtractor", "Full Subtractor",
    "D Flipflop", "JK Flipflop", "Random Generator",
}
KEY_ROWS = [[0, 1, 2, 3], [4, 5, 6]]
KEY_MEANINGS = [
    "顺时针旋转（上）", "软降（下）", "左移", "右移",
    "硬降", "暂停 / 继续", "开始 / 重新开始",
]
KEY_TITLES = ["↑ 顺时针", "↓ 软降", "← 左移", "→ 右移", "硬降", "暂停 / 继续", "开始 / 重开"]
NAMESPACE = uuid.UUID("09aefc1d-86a6-5a68-8ab5-22127ee0b042")
FRONT_Z = 0.24
PIXEL_PITCH = 0.16


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def status_of(document):
    status = document["Experiment"]["StatusSave"]
    return json.loads(status) if isinstance(status, str) else status


def store_status(document, status):
    document["Experiment"]["StatusSave"] = json.dumps(status, ensure_ascii=False, separators=(",", ":"))


def position(x, y, z):
    # PhysicsLab stores native Cartesian coordinates in x,z,y order.
    return f"{x:.6f},{z:.6f},{y:.6f}"


def unpack_position(value):
    x, z, y = (float(token) for token in value.split(","))
    assert all(math.isfinite(token) for token in (x, y, z)), "non-finite element position"
    return x, y, z


def machine_label(element):
    return element.get("MachineLabel") or element.get("Label") or ""


def port_elements(status):
    ports = {}
    for element in status["Elements"]:
        name = machine_label(element)
        if re.fullmatch(r"pix\[\d+\]|in\[\d+\]|random_bits\[\d+\]|rng_bits\[\d+\]|lines\[\d+\]|clk|rst_n|game_over|paused", name):
            assert name not in ports, f"duplicate public label: {name}"
            ports[name] = element
    return ports


def inspect(document, physical_rng=False, require_layout=False, automatic_clock=False):
    status = status_of(document)
    elements, wires = status["Elements"], status["Wires"]
    by_id = {element["Identifier"]: element for element in elements}
    assert len(by_id) == len(elements), "duplicate physical identifiers"
    histogram = Counter(element["ModelID"] for element in elements)
    assert set(histogram) <= PIN_COUNTS.keys(), f"unknown physical models: {histogram}"
    incidence = Counter()
    for wire in wires:
        for endpoint in ("Source", "Target"):
            assert wire[endpoint] in by_id, "wire refers to a missing element"
            pin = wire[endpoint + "Pin"]
            assert isinstance(pin, int) and 0 <= pin < PIN_COUNTS[by_id[wire[endpoint]]["ModelID"]], "invalid physical pin"
            incidence[(wire[endpoint], pin)] += 1
    ports = port_elements(status)
    expected = {f"pix[{bit}]" for bit in range(256)} | {f"in[{bit}]" for bit in range(7)} | {
        f"lines[{bit}]" for bit in range(8)} | {"clk", "rst_n", "game_over", "paused"}
    expected |= {f"{'rng_bits' if physical_rng else 'random_bits'}[{bit}]" for bit in range(4)}
    assert set(ports) == expected, f"public port mismatch: missing={expected - ports.keys()}, extra={ports.keys() - expected}"
    for name, element in ports.items():
        is_input = name in {"clk", "rst_n"} or name.startswith(("in[", "random_bits["))
        expected_model = "Yes Gate" if name == "clk" and automatic_clock else "Logic Input" if is_input else "Logic Output"
        assert element["ModelID"] == expected_model, f"wrong port model: {name}"
        assert incidence[(element["Identifier"], 0)], f"unconnected port: {name}"
    inputs = [element for element in elements if element["ModelID"] == "Logic Input"]
    public_inputs = [element for element in inputs if machine_label(element) in ports]
    internal_constants = [element for element in inputs if machine_label(element) not in ports]
    assert len(public_inputs) == (9 if physical_rng else 13) - int(automatic_clock), "extra game keys or missing input infrastructure"
    assert all(not machine_label(element) and element["Properties"]["开关"] in (0, 1)
               for element in internal_constants), "unexpected extra input switch"
    assert histogram["Random Generator"] == int(physical_rng), "incorrect native RNG count"
    assert histogram["Square Source"] == histogram["Ground Component"] == int(automatic_clock), "incorrect native automatic clock hardware"
    if automatic_clock:
        assert incidence[(ports["clk"]["Identifier"], 1)], "automatic clock buffer output is unconnected"
    if physical_rng:
        rng = next(element for element in elements if element["ModelID"] == "Random Generator")
        assert all(incidence[(rng["Identifier"], bit)] for bit in range(6)), "native RNG has an unconnected pin"
        assert rng["Properties"] == {"高电平": 3, "低电平": 0, "锁定": 1}, "native RNG properties do not match the catalog"
    if require_layout:
        coordinates = [unpack_position(element["Position"]) for element in elements]
        assert len(set(coordinates)) == len(coordinates), "overlapping element centers"
        for bit in range(256):
            pixel = ports[f"pix[{bit}]"]
            expected_position = position(-1.2 + (bit % 16) * PIXEL_PITCH,
                                         1.2 - (bit // 16) * PIXEL_PITCH, FRONT_Z)
            assert pixel["Position"] == expected_position, "display geometry/index mismatch"
            assert pixel["Rotation"] == "0,180,0", "display must face the front"
        camera = document["Experiment"]["CameraSave"]
        camera = json.loads(camera) if isinstance(camera, str) else camera
        assert camera["TargetRotation"] == "90,0,0", "camera must face the display plane"
    return status, ports, {
        "elements": len(elements), "wires": len(wires), "models": dict(sorted(histogram.items())),
        "display_pixels": 256, "game_keys": 7, "logic_inputs": len(inputs),
        "public_input_switches": len(public_inputs), "internal_constant_inputs": len(internal_constants),
        "logic_outputs": histogram["Logic Output"], "native_random_generators": histogram["Random Generator"],
        "visible_pixel_outputs": 256, "hidden_read_only_output_probes": histogram["Logic Output"] - 256,
        "automatic_clock": automatic_clock,
        "all_identifiers_unique": True, "all_wire_endpoints_valid": True, "all_pin_ranges_valid": True,
    }


def electrical_elements(status):
    excluded = {"Position", "Rotation", "Label", "MachineLabel", "ControlMeaning", "DisplayLabel"}
    return {
        element["Identifier"]: {key: value for key, value in element.items() if key not in excluded}
        for element in status["Elements"]
    }


def place(element, x, y, z=FRONT_Z):
    element["Position"] = position(x, y, z)
    element["Rotation"] = "0,180,0"


def visible_label(element, name, meaning):
    element["MachineLabel"] = name
    element["ControlMeaning"] = meaning
    element["DisplayLabel"] = meaning
    element["Label"] = f"{name} {meaning}"


def arrange(document, physical_rng=False, initial_reset=1):
    status, ports, _ = inspect(document, physical_rng)
    before_wires = deepcopy(status["Wires"])
    # Switch defaults are an explicit startup condition, not saved register state.
    for element in ports.values():
        if element["ModelID"] == "Logic Input":
            element["Properties"]["开关"] = int(machine_label(element) == "rst_n") * initial_reset
    before_electrical = electrical_elements(status)
    geometry = {
        "width": 16, "height": 16, "pixel_index": "y*16+x", "pixel_pitch": PIXEL_PITCH,
        "pixel_origin": [-1.2, 1.2, FRONT_Z], "front_rotation_plsav": "0,180,0",
        "board": {"x": 0, "y": 0, "width": 10, "height": 16}, "divider_x": 10,
        "next_preview": {"x": 12, "y": 1, "width": 4, "height": 4},
        "sidebar": {"pause_pixel": [12, 6], "game_over_pixel": [14, 6],
                    "lines_low_bits": [[12 + bit, 8] for bit in range(4)],
                    "lines_high_bits": [[12 + bit, 9] for bit in range(4)]},
        "camera": {"normal_view_rotation_plsav": "90,0,0", "distance": 5.8,
                   "vision_center": [0, -0.25, FRONT_Z]},
        "keyboard_rows": [], "infrastructure": {}, "status_outputs": [],
        "component_occupancy": {"small_cells": [1, 1], "big_cells": [2, 2],
                                "native_cell_pitch": [0.16, 0.08], "layer_pitch": 0.12},
    }
    placed = set()
    for bit in range(256):
        element = ports[f"pix[{bit}]"]
        place(element, -1.2 + (bit % 16) * PIXEL_PITCH, 1.2 - (bit // 16) * PIXEL_PITCH)
        placed.add(element["Identifier"])
    for row_index, row in enumerate(KEY_ROWS):
        row_geometry = []
        left = -(len(row) - 1) * 0.24
        for column, bit in enumerate(row):
            name = f"in[{bit}]"
            element = ports[name]
            x, y = left + column * 0.48, -1.52 - row_index * 0.28
            place(element, x, y)
            visible_label(element, name, KEY_MEANINGS[bit])
            placed.add(element["Identifier"])
            row_geometry.append({"port": name, "title": KEY_TITLES[bit], "meaning": KEY_MEANINGS[bit],
                                 "identifier": element["Identifier"], "position": [x, y, FRONT_Z]})
        geometry["keyboard_rows"].append(row_geometry)
    for name, meaning in (("clk", "时钟（每次 0→1 为一步）"),
                          ("rst_n", "复位初始化（0 复位，1 运行）")):
        element = ports[name]
        visible_label(element, name, meaning)
        if name == "clk":
            place(element, -1.7, -1.55)
            placed.add(element["Identifier"])
        geometry["infrastructure"][name] = {"identifier": element["Identifier"], "meaning": meaning,
                                              "visible": name == "clk",
                                              "initial_switch": initial_reset if name == "rst_n" else 0}
    status_names = ["game_over", "paused"] + [f"lines[{bit}]" for bit in range(8)]
    for index, name in enumerate(status_names):
        element = ports[name]
        visible_label(element, name, "游戏结束" if name == "game_over" else "已暂停" if name == "paused" else f"消行计数 bit{index - 2}")
        geometry["status_outputs"].append({"port": name, "identifier": element["Identifier"], "visible": False})
    if physical_rng:
        rng = next(element for element in status["Elements"] if element["ModelID"] == "Random Generator")
        geometry["infrastructure"]["random_generator"] = {
            "identifier": rng["Identifier"], "visible": False,
            "bit_to_pin": {str(bit): 3 - bit for bit in range(4)}, "clock_pin": 4, "reset_n_pin": 5,
        }
    else:
        for bit in range(4):
            element = ports[f"random_bits[{bit}]"]
            place(element, -1.72, 0.30 - bit * 0.28)
            visible_label(element, f"random_bits[{bit}]", f"随机测试输入 bit{bit}")
            placed.add(element["Identifier"])
    internals = [element for element in status["Elements"] if element["Identifier"] not in placed]
    # Use the wrapper's native occupancy convention: .16 by .08 per cell,
    # two by two cells for macros. Every layer has a fresh occupancy map.
    width, height = 16, 32
    occupied = set()
    layer = 0
    occupancy_checks = 0
    for element in internals:
        w = h = 2 if element["ModelID"] in BIG_MODELS else 1
        while True:
            candidate = next(((x, y) for y in range(height - h + 1) for x in range(width - w + 1)
                              if all((x + dx, y + dy) not in occupied for dx in range(w) for dy in range(h))), None)
            if candidate is not None:
                break
            layer += 1
            occupied.clear()
        x, y = candidate
        reserved = {(x + dx, y + dy) for dx in range(w) for dy in range(h)}
        assert not occupied & reserved, "internal component footprint overlap"
        occupied.update(reserved)
        occupancy_checks += 1
        place(element, -1.2 + (x + (w - 1) / 2) * 0.16,
              1.2 - (y + (h - 1) / 2) * 0.08, -0.12 - layer * 0.12)
    by_id = {element["Identifier"]: element for element in status["Elements"]}
    for item in list(geometry["infrastructure"].values()) + geometry["status_outputs"]:
        item["position"] = list(unpack_position(by_id[item["identifier"]]["Position"]))
    assert before_wires == status["Wires"], "relayout changed electrical wires"
    assert before_electrical == electrical_elements(status), "relayout changed electrical component properties"
    geometry["internal_elements"] = len(internals)
    geometry["internal_layers"] = layer + 1 if internals else 0
    geometry["all_internal_footprints_nonoverlapping"] = occupancy_checks == len(internals)
    geometry["all_internal_elements_behind_display"] = all(unpack_position(element["Position"])[2] < FRONT_Z for element in internals)
    store_status(document, status)
    document["Summary"]["Subject"] = "16×16 俄罗斯方块：原生随机发生器" if physical_rng else "16×16 俄罗斯方块：独立随机输入验证"
    document["Summary"]["Description"] = [
        "256 个独立 Logic Output 构成实际 16×16 屏幕，pix[y*16+x]；左上为 (0,0)。",
        "左侧 10×16 为游戏区；x=10 为分隔线；右上 4×4 为下一方块预览。",
        "第一排：顺时针旋转（上）、软降（下）、左移、右移；第二排：硬降、暂停/继续、开始/重开。",
        "加载时 clk=0、rst_n=1、七个游戏开关均为0；持续输入完整时钟，硬件启动复位后自动开始。"
        if initial_reset else "加载时 clk=0、rst_n=0、七个游戏开关均为0；保持复位并输入至少两次完整时钟。",
        "rst_n 正常运行时保持1；若手动复位，clk=0 时置0，保持至少两次完整时钟，再在 clk=0 时置1。",
        "开关在时钟低电平时改变；按键后释放。时钟与初始化复位为基础设施，不是游戏按键。",
        "原生 Random Generator 的 q3..q0 为物理 pin0..3，clk pin4，reset_n pin5。"
        if physical_rng else "四个 random_bits 输入仅供与独立 RTL 逐位比较；游戏交付版由原生随机发生器驱动。",
        "内部逻辑使用互不重叠的逐层布局，位于显示平面背面；全部导线及元件保留。",
    ]
    camera = document["Experiment"].get("CameraSave")
    camera = json.loads(camera) if isinstance(camera, str) and camera else camera or {}
    # The display lies in native x/y; camera X=90 views its normal directly.
    camera.update({"VisionCenter": position(0, -0.25, FRONT_Z), "TargetRotation": "90,0,0", "Distance": 5.8})
    document["Experiment"]["CameraSave"] = json.dumps(camera, separators=(",", ":"))
    _, _, report = inspect(document, physical_rng, require_layout=True)
    report.update({"electrical_relayout_unchanged": True, "internal_layers": geometry["internal_layers"],
                   "all_internal_footprints_nonoverlapping": True, "all_components_placed": True})
    return report, geometry


def make_element(name, model, label):
    return {
        "Identifier": str(uuid.uuid5(NAMESPACE, name)), "ModelID": model, "Label": label,
        "IsBroken": False, "IsLocked": True,
        "Properties": {"高电平": 3, "低电平": 0, "锁定": 1, **({"状态": 0} if model == "Logic Output" else {})},
        "Statistics": {}, "Position": position(0, 0, 0), "Rotation": "0,180,0",
        "DiagramCached": False, "DiagramPosition": {"X": 0, "Y": 0, "Magnitude": 0}, "DiagramRotation": 0,
    }


def add_physical_rng(document):
    status, ports, before_report = inspect(document)
    rng = make_element("tetris16-native-rng", "Random Generator", "随机发生器（4位）")
    old_to_bit = {ports[f"random_bits[{bit}]"]["Identifier"]: bit for bit in range(4)}
    original_wires = deepcopy(status["Wires"])
    replaced_endpoints = Counter()
    for wire in status["Wires"]:
        for endpoint in ("Source", "Target"):
            if wire[endpoint] in old_to_bit:
                bit = old_to_bit[wire[endpoint]]
                assert wire[endpoint + "Pin"] == 0, "random bit input has an unexpected pin"
                wire[endpoint] = rng["Identifier"]
                wire[endpoint + "Pin"] = 3 - bit
                replaced_endpoints[bit] += 1
    assert set(replaced_endpoints) == set(range(4)), "one random input net was dropped"
    # Prove the rewrite is an endpoint substitution of every original wire.
    for original, rewritten in zip(original_wires, status["Wires"]):
        expected = deepcopy(original)
        for endpoint in ("Source", "Target"):
            if expected[endpoint] in old_to_bit:
                bit = old_to_bit[expected[endpoint]]
                expected[endpoint] = rng["Identifier"]
                expected[endpoint + "Pin"] = 3 - bit
        assert rewritten == expected, "RNG substitution dropped or changed an unrelated connection"
    status["Elements"] = [element for element in status["Elements"] if element["Identifier"] not in old_to_bit]
    status["Elements"].append(rng)
    def wire(source, source_pin, target, target_pin):
        return {"Source": source, "SourcePin": source_pin, "Target": target,
                "TargetPin": target_pin, "ColorName": "蓝色导线"}
    status["Wires"].extend([
        wire(ports["clk"]["Identifier"], 0, rng["Identifier"], 4),
        wire(ports["rst_n"]["Identifier"], 0, rng["Identifier"], 5),
    ])
    for bit in range(4):
        probe = make_element(f"tetris16-rng-probe-{bit}", "Logic Output", f"rng_bits[{bit}]")
        status["Elements"].append(probe)
        status["Wires"].append(wire(rng["Identifier"], 3 - bit, probe["Identifier"], 0))
    assert len(status["Wires"]) == len(original_wires) + 6, "RNG hookup changed original wire count"
    assert len(status["Elements"]) == before_report["elements"] + 1, "RNG replacement changed unexpected components"
    store_status(document, status)
    inspect(document, physical_rng=True)
    return {
        "removed_input_elements": 4, "added_native_rng_elements": 1, "added_read_only_probe_elements": 4,
        "added_wires": 6, "retained_original_wires": len(original_wires),
        "replacement_endpoints_by_bit": {str(bit): replaced_endpoints[bit] for bit in range(4)},
        "bit_to_physical_pin": {str(bit): 3 - bit for bit in range(4)}, "clock_pin": 4, "reset_n_pin": 5,
        "all_original_connections_preserved": True, "no_external_random_inputs_remaining": True,
    }


def add_automatic_clock(document, geometry, frequency):
    """Replace the manual clock driver with the catalog analog/digital bridge."""
    assert 0 < frequency <= 20000, "clock frequency must be greater than zero and no more than 20 kHz"
    status, ports, before_report = inspect(document, physical_rng=True, require_layout=True)
    old_clock = ports["clk"]["Identifier"]
    source = make_element("tetris16-square-source", "Square Source", "自动时钟（方波）")
    source["Properties"] = {"电压": 1.5, "内阻": 0.5, "频率": frequency,
                            "偏移": 1.5, "占空比": 0.5, "锁定": 1}
    source["Statistics"] = {"电流": 0, "功率": 0, "电压": 0}
    ground = make_element("tetris16-clock-ground", "Ground Component", "时钟接地")
    ground["Properties"] = {"锁定": 1}
    ground["Statistics"] = {"电流": 0}
    buffer = make_element("tetris16-clock-buffer", "Yes Gate", "clk 自动时钟数字桥")
    buffer["Properties"] = {"高电平": 2.5, "低电平": 0.5, "锁定": 1}
    buffer["MachineLabel"] = "clk"
    buffer["ControlMeaning"] = "自动时钟输出"
    original_wires = deepcopy(status["Wires"])
    endpoints = 0
    for wire in status["Wires"]:
        for endpoint in ("Source", "Target"):
            if wire[endpoint] == old_clock:
                assert wire[endpoint + "Pin"] == 0, "manual clock has an unexpected pin"
                wire[endpoint] = buffer["Identifier"]
                wire[endpoint + "Pin"] = 1
                endpoints += 1
    assert endpoints, "manual clock input was unconnected"
    for original, rewritten in zip(original_wires, status["Wires"]):
        expected = deepcopy(original)
        for endpoint in ("Source", "Target"):
            if expected[endpoint] == old_clock:
                expected[endpoint] = buffer["Identifier"]
                expected[endpoint + "Pin"] = 1
        assert expected == rewritten, "automatic clock changed an unrelated connection"
    status["Elements"] = [element for element in status["Elements"] if element["Identifier"] != old_clock]
    # A fresh depth layer keeps clock hardware hidden and clears existing cells.
    back_z = min(unpack_position(element["Position"])[2] for element in status["Elements"]) - 0.12
    for element, x in ((source, -0.64), (ground, 0), (buffer, 0.64)):
        place(element, x, 0, back_z)
        status["Elements"].append(element)
    for source_id, source_pin, target_id, target_pin in (
        (source["Identifier"], 0, buffer["Identifier"], 0),
        (source["Identifier"], 1, ground["Identifier"], 0),
    ):
        status["Wires"].append({"Source": source_id, "SourcePin": source_pin,
                                "Target": target_id, "TargetPin": target_pin, "ColorName": "蓝色导线"})
    assert len(status["Wires"]) == len(original_wires) + 2, "automatic clock dropped original wires"
    assert len(status["Elements"]) == before_report["elements"] + 2, "unexpected automatic clock element count"
    store_status(document, status)
    geometry["infrastructure"]["clk"] = {
        "identifier": buffer["Identifier"], "meaning": "自动时钟输出", "visible": False,
        "position": list(unpack_position(buffer["Position"])), "output_pin": 1,
    }
    for key, element in (("clock_source", source), ("clock_ground", ground)):
        geometry["infrastructure"][key] = {"identifier": element["Identifier"], "visible": False,
                                            "position": list(unpack_position(element["Position"]))}
    geometry["internal_elements"] += 3
    geometry["internal_layers"] += 1
    geometry["automatic_clock_frequency_hz"] = frequency
    document["Summary"]["Subject"] = "16×16 俄罗斯方块：原生随机发生器与自动时钟"
    document["Summary"]["Description"][3] = (
        "加载时 rst_n=1、七个游戏开关均为0；开始仿真后，硬件启动复位并自动开始游戏。"
        if ports["rst_n"]["Properties"]["开关"] else
        "加载时 rst_n=0、七个游戏开关均为0；完成复位后将背面的 rst_n 置1，自动时钟继续运行。"
    )
    document["Summary"]["Description"][5] = "七个游戏开关按下后释放；软降可保持。初始化复位与时钟硬件隐藏在显示平面背面。"
    document["Summary"]["Description"].append(
        f"原生 Square Source 提供 {frequency:g} Hz 时钟；3V/0V 方波经 Yes Gate 数字化，Ground Component 为回路接地。")
    _, _, report = inspect(document, physical_rng=True, require_layout=True, automatic_clock=True)
    report.update({
        "frequency_hz": frequency, "voltage_high": 3, "voltage_low": 0,
        "duty": 0.5, "threshold_low": 0.5, "threshold_high": 2.5,
        "replaced_clock_endpoints": endpoints, "retained_original_wires": len(original_wires),
        "all_original_connections_preserved": True, "internal_layers": geometry["internal_layers"],
        "all_components_placed": True, "all_clock_hardware_hidden": True,
        "all_internal_footprints_nonoverlapping": True, "all_internal_elements_behind_display": True,
        "proof_scope": "Gameplay oracle replays the manual-clock SAV. The automatic analog clock bridge has a separate native proof; full timed automatic gameplay is not claimed.",
    })
    return report


def source_manifest(source):
    """Fingerprint the local include closure consumed by the frozen converter."""
    result = {}
    def visit(path):
        path = path.resolve()
        if str(path) in result:
            return
        result[str(path)] = sha256(path)
        for include in re.findall(r'^\s*`include\s+"([^"]+)"', path.read_text(), re.MULTILINE):
            visit(path.parent / include)
    visit(source)
    return result


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def cgroup_limits(cgroup):
    unified = next((line.split(":", 2)[2] for line in cgroup.splitlines() if line.startswith("0::")), None)
    result = {}
    if unified:
        directory = Path("/sys/fs/cgroup") / unified.lstrip("/")
        for name in ("memory.max", "memory.swap.max", "memory.events"):
            path = directory / name
            if path.is_file():
                result[name] = path.read_text().strip()
    return result


def order_public_io(document):
    """Put public outputs first without changing any physical object or net."""
    status = status_of(document)
    before_objects = {element["Identifier"]: deepcopy(element) for element in status["Elements"]}
    before_electrical = electrical_elements(status)
    before_wires = deepcopy(status["Wires"])
    outputs, inputs, internals = [], [], []
    def output_key(element):
        name = machine_label(element)
        pixel = re.fullmatch(r"pix\[(\d+)\]", name)
        if pixel:
            return 0, int(pixel[1])
        if name == "game_over":
            return 1, 0
        if name == "paused":
            return 1, 1
        lines = re.fullmatch(r"lines\[(\d+)\]", name)
        if lines:
            return 2, int(lines[1])
        probe = re.fullmatch(r"rng_bits\[(\d+)\]", name)
        if probe:
            return 3, int(probe[1])
        return None
    def input_key(element):
        name = machine_label(element)
        if name in ("clk", "rst_n"):
            return 0, int(name == "rst_n")
        key = re.fullmatch(r"in\[(\d+)\]", name)
        if key:
            return 1, int(key[1])
        random = re.fullmatch(r"random_bits\[(\d+)\]", name)
        if random:
            return 2, int(random[1])
        return None
    for element in status["Elements"]:
        if element["ModelID"] == "Logic Output" and output_key(element) is not None:
            outputs.append(element)
        elif element["ModelID"] == "Logic Input" and input_key(element) is not None:
            inputs.append(element)
        else:
            internals.append(element)
    outputs.sort(key=output_key)
    inputs.sort(key=input_key)
    old_indices = {element["Identifier"]: index for index, element in enumerate(status["Elements"])}
    old_output_indices = [old_indices[element["Identifier"]] for element in outputs]
    old_internal_ids = [element["Identifier"] for element in internals]
    status["Elements"] = outputs + inputs + internals
    assert before_electrical == electrical_elements(status), "element ordering changed the electrical map"
    assert before_objects == {element["Identifier"]: element for element in status["Elements"]}, "element ordering changed a physical object"
    assert before_wires == status["Wires"], "element ordering changed the exact wire array"
    assert old_internal_ids == [element["Identifier"] for element in status["Elements"][len(outputs) + len(inputs):]], "internal order changed"
    assert [machine_label(element) for element in status["Elements"][:256]] == [f"pix[{bit}]" for bit in range(256)], "pixel array order is incorrect"
    store_status(document, status)
    return {
        "public_outputs_first": len(outputs), "public_inputs_next": len(inputs),
        "internals_in_original_order": len(internals), "elements": len(status["Elements"]),
        "wires": len(status["Wires"]), "old_public_output_index_min": min(old_output_indices),
        "old_public_output_index_max": max(old_output_indices),
        "old_public_output_index_mean": sum(old_output_indices) / len(old_output_indices),
        "new_public_output_index_min": 0, "new_public_output_index_max": len(outputs) - 1,
        "new_public_output_index_mean": (len(outputs) - 1) / 2,
        "complete_element_objects_unchanged": True, "electrical_map_unchanged": True,
        "exact_wire_array_unchanged": True, "identifiers_properties_positions_pins_unchanged": True,
    }


def reorder_exports(source, output):
    source, output = source.resolve(), output.resolve()
    assert source != output, "ordering must preserve the original candidate directory"
    assert not output.exists(), "ordering destination already exists; use a new candidate directory"
    output.mkdir(parents=True)
    files = ["export-summary.json", "tetris16-O4.log", "tetris16-O4-raw.sav",
             "tetris16-O4-random-inputs.sav", "tetris16-O4.sav", "tetris16-O4-automatic.sav",
             "tetris16-O4-random-inputs-geometry.json", "tetris16-O4-geometry.json",
             "tetris16-O4-automatic-geometry.json"]
    for name in files:
        shutil.copy2(source / name, output / name)
    summary = json.loads((output / "export-summary.json").read_text())
    receipts = {}
    for section, name, physical_rng, automatic_clock in (
        ("deterministic_core", "tetris16-O4-random-inputs.sav", False, False),
        ("primary", "tetris16-O4.sav", True, False),
        ("automatic", "tetris16-O4-automatic.sav", True, True),
    ):
        path = output / name
        before_hash = sha256(path)
        document = json.loads(path.read_text())
        _, _, before = inspect(document, physical_rng=physical_rng, require_layout=True, automatic_clock=automatic_clock)
        proof = order_public_io(document)
        path.write_text(json.dumps(document, ensure_ascii=False, separators=(",", ":")) + "\n")
        _, _, after = inspect(json.loads(path.read_text()), physical_rng=physical_rng, require_layout=True, automatic_clock=automatic_clock)
        assert before == after, "element ordering changed structural counts or validity"
        assert sha256(source / name) == before_hash, "original trial SAV changed"
        proof.update({"before_sha256": before_hash, "after_sha256": sha256(path), "save": name,
                      "structural_report_unchanged": True})
        receipts[section] = proof
        summary[section]["sha256"] = proof["after_sha256"]
        summary[section]["element_ordering"] = proof
    summary["ordering_only_candidate"] = {"source": str(source), "output": str(output),
                                           "rtl_and_converter_unchanged": True, "receipts": receipts}
    write_json(output / "element-ordering-proof.json", summary["ordering_only_candidate"])
    write_json(output / "export-summary.json", summary)
    print(json.dumps(summary["ordering_only_candidate"], ensure_ascii=False), flush=True)


def render_svg(frame, geometry, output):
    assert frame.get("validated") is True, "review image requires an independently validated frame"
    assert geometry["width"] == geometry["height"] == 16
    value = frame["pix"]
    assert isinstance(value, str) and re.fullmatch(r"(?:0x)?[0-9a-fA-F]{64}", value), "frame pix must contain exactly 256 known bits"
    pixels = int(value, 16)
    caption = html.escape(frame.get("caption", "独立 RTL 与 SAV 逐位验证通过的实际画面"))
    source = html.escape(frame.get("source", ""))
    lines = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1040" height="970" viewBox="0 0 1040 970">',
        '<style>text{font-family:"Noto Sans CJK SC","Microsoft YaHei",sans-serif;fill:#e5e7eb}.muted{fill:#94a3b8}.key{fill:#1e293b;stroke:#64748b;stroke-width:2}</style>',
        '<rect width="1040" height="970" fill="#0b1220"/>',
        '<text x="46" y="52" font-size="28" font-weight="700">16×16 俄罗斯方块 · 实际像素画面</text>',
        f'<text class="muted" x="46" y="82" font-size="15">{caption}</text>',
        '<rect x="40" y="110" width="672" height="672" rx="8" fill="#121e30" stroke="#475569"/>',
    ]
    for bit in range(256):
        column, row = bit % 16, bit // 16
        lit = bool(pixels & (1 << bit))
        fill = ("#fbbf24" if column == 10 else "#a78bfa" if column >= 12 and 1 <= row <= 4 else "#34d399") if lit else "#172436"
        lines.append(f'<rect x="{49 + column * 41}" y="{119 + row * 41}" width="34" height="34" rx="6" fill="{fill}" stroke="#334155"><title>pix[{bit}] ({column},{row}) = {int(lit)}</title></rect>')
    lines.extend([
        '<text x="749" y="149" font-size="20" font-weight="700">原生电路</text>',
        '<text class="muted" x="749" y="183" font-size="16">游戏区：10×16</text>',
        '<text class="muted" x="749" y="213" font-size="16">下一块：右上 4×4</text>',
        '<text class="muted" x="749" y="243" font-size="16">独立 LED：256 个</text>',
        '<text class="muted" x="749" y="273" font-size="16">游戏按键：4 + 3</text>',
        '<text class="muted" x="749" y="303" font-size="16">随机：Random Generator</text>',
        f'<text x="749" y="359" font-size="17">消行：{int(frame.get("lines", 0))}</text>',
        f'<text x="749" y="391" font-size="17">暂停：{"是" if frame.get("paused") else "否"}</text>',
        f'<text x="749" y="423" font-size="17">结束：{"是" if frame.get("game_over") else "否"}</text>',
        '<text class="muted" x="749" y="483" font-size="14">pix[y×16+x]</text>',
        '<text class="muted" x="749" y="507" font-size="14">左上 (0,0)，向右 / 向下</text>',
        '<text class="muted" x="749" y="558" font-size="14">clk / rst_n 为初始化设施</text>',
        '<text class="muted" x="749" y="582" font-size="14">内部逻辑位于显示平面背面</text>',
    ])
    for row_index, row in enumerate(geometry["keyboard_rows"]):
        start_x = 54 + (4 - len(row)) * 83
        for column, key in enumerate(row):
            x, y = start_x + column * 165, 801 + row_index * 67
            title = html.escape(key["title"])
            port = html.escape(key["port"])
            lines.append(f'<rect class="key" x="{x}" y="{y}" width="151" height="56" rx="10"/>')
            lines.append(f'<text x="{x + 75}" y="{y + 24}" text-anchor="middle" font-size="17">{title}</text>')
            lines.append(f'<text class="muted" x="{x + 75}" y="{y + 45}" text-anchor="middle" font-size="12">{port}</text>')
    lines.append(f'<text class="muted" x="46" y="950" font-size="12">{source}</text>')
    lines.append('</svg>')
    output.write_text("\n".join(lines) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path)
    parser.add_argument("--repo", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--source", default="test/0036.tetris16x16/tetris16_top.v")
    parser.add_argument("--top", default="tetris16_external_rng_top")
    parser.add_argument("--timeout", type=int, default=3600)
    parser.add_argument("--initial-reset", type=int, choices=(0, 1), default=1,
                        help="rst_n switch default; 1 is for the hardware-bootstrap top")
    parser.add_argument("--clock-frequency", type=float, default=64)
    parser.add_argument("--render-frame", type=Path)
    parser.add_argument("--geometry", type=Path)
    parser.add_argument("--svg", type=Path)
    parser.add_argument("--reorder-from", type=Path,
                        help="copy a complete export candidate into a new --output and order IO only")
    args = parser.parse_args()
    if args.render_frame:
        assert args.geometry and args.svg, "render mode requires --geometry and --svg"
        render_svg(json.loads(args.render_frame.read_text()), json.loads(args.geometry.read_text()), args.svg)
        print(json.dumps({"svg": str(args.svg), "sha256": sha256(args.svg), "validated_frame": str(args.render_frame)}))
        return
    if args.reorder_from:
        assert args.output, "ordering mode requires a new --output directory"
        reorder_exports(args.reorder_from, args.output)
        return
    assert args.binary and args.repo and args.output, "export mode requires --binary, --repo and --output"
    binary, repo, output = args.binary.resolve(), args.repo.resolve(), args.output.resolve()
    source = repo / args.source
    output.mkdir(parents=True, exist_ok=True)
    manifest = source_manifest(source)
    binary_hash = sha256(binary)
    cgroup = Path("/proc/self/cgroup").read_text().strip()
    limits_before = cgroup_limits(cgroup)
    raw = output / "tetris16-O4-raw.sav"
    command = [str(binary), str(raw), str(source), "--top", args.top, "-O4",
               "--strict-export", "--no-compact-io", "--report", "--layout", "fast"]
    started = time.monotonic()
    completed = subprocess.run(command, cwd=repo, text=True, capture_output=True, timeout=args.timeout)
    log = completed.stdout + completed.stderr
    (output / "tetris16-O4.log").write_text(log)
    assert completed.returncode == 0, "Tetris converter failed; see tetris16-O4.log"
    assert re.search(r"\blayout=.*?\bskipped=0\b", log), "converter left synthesized components unplaced"
    document = json.loads(raw.read_text())
    deterministic_report, deterministic_geometry = arrange(document, initial_reset=args.initial_reset)
    deterministic_ordering = order_public_io(document)
    deterministic = output / "tetris16-O4-random-inputs.sav"
    deterministic.write_text(json.dumps(document, ensure_ascii=False, separators=(",", ":")) + "\n")
    inspect(json.loads(deterministic.read_text()), require_layout=True)
    write_json(output / "tetris16-O4-random-inputs-geometry.json", deterministic_geometry)
    physical = deepcopy(document)
    hookup = add_physical_rng(physical)
    physical_report, physical_geometry = arrange(physical, physical_rng=True, initial_reset=args.initial_reset)
    physical_ordering = order_public_io(physical)
    physical_save = output / "tetris16-O4.sav"
    physical_save.write_text(json.dumps(physical, ensure_ascii=False, separators=(",", ":")) + "\n")
    inspect(json.loads(physical_save.read_text()), physical_rng=True, require_layout=True)
    write_json(output / "tetris16-O4-geometry.json", physical_geometry)
    automatic = deepcopy(physical)
    automatic_geometry = deepcopy(physical_geometry)
    automatic_report = add_automatic_clock(automatic, automatic_geometry, args.clock_frequency)
    automatic_ordering = order_public_io(automatic)
    automatic_save = output / "tetris16-O4-automatic.sav"
    automatic_save.write_text(json.dumps(automatic, ensure_ascii=False, separators=(",", ":")) + "\n")
    inspect(json.loads(automatic_save.read_text()), physical_rng=True, require_layout=True, automatic_clock=True)
    write_json(output / "tetris16-O4-automatic-geometry.json", automatic_geometry)
    assert source_manifest(source) == manifest, "RTL sources changed during export"
    assert sha256(binary) == binary_hash, "frozen converter changed during export"
    deterministic_report.update({"save": deterministic.name, "sha256": sha256(deterministic),
                                  "element_ordering": deterministic_ordering})
    physical_report.update({"save": physical_save.name, "sha256": sha256(physical_save), "rng_hookup": hookup,
                             "element_ordering": physical_ordering})
    automatic_report.update({"save": automatic_save.name, "sha256": sha256(automatic_save),
                              "element_ordering": automatic_ordering})
    result = {
        "passed": True, "top": args.top, "optimization_level": 4, "command": command,
        "binary_sha256": binary_hash, "source_manifest": manifest, "cgroup": cgroup,
        "cgroup_limits_before": limits_before, "cgroup_limits_after": cgroup_limits(cgroup),
        "raw_sha256": sha256(raw), "seconds": round(time.monotonic() - started, 3),
        "primary": physical_report, "deterministic_core": deterministic_report, "automatic": automatic_report,
        "startup": {"clk": 0, "rst_n": args.initial_reset, "game_switches": [0] * 7,
                    "startup_reset": "Hardware bootstrap" if args.initial_reset else "Manual reset",
                    "manual_reset_clock_pulses": 2, "release_reset_at_clk": 0,
                    "after_reset": "Hold rst_n=1; continue clocks. The game starts after hardware initialization, current/next random samples and spawn. Pulse in[6] to restart."},
    }
    write_json(output / "export-summary.json", result)
    print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
