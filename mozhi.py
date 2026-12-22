#!/usr/bin/env python3
"""墨滞 B 线：停顿事件基线、特征、提示与可解释推理。"""

from __future__ import annotations

import argparse
import csv
import json
import math
import random
import re
import sys
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence


KINDS = ("卡点", "正常思考", "走神或离开", "翻找资料")
VERSION = "0.1.0"
PAUSE_MIN_MS = 2_000
PRE_WINDOW_MS = 10_000
POST_WINDOW_MS = 30_000
LONG_PAUSE_MS = 60_000
FEATURE_NAMES = (
    "pause_duration_ms",
    "pre_point_count",
    "post_point_count",
    "pre_stroke_count",
    "post_stroke_count",
    "pre_speed_mean_px_s",
    "post_speed_mean_px_s",
    "pre_pressure_mean",
    "post_pressure_mean",
    "pre_tilt_mean",
    "post_tilt_mean",
    "post_erase_stroke_count",
    "post_back_count",
    "pause_page_change_count",
    "pause_scroll_count",
    "post_question_jump_count",
    "post_help_count",
    "pause_touch_count",
    "post_continuation_ratio",
    "cross_context_post_point_count",
)
CSV_METADATA_COLUMNS = ("event_id", "t", "page", "kind")
CSV_COLUMNS = CSV_METADATA_COLUMNS + FEATURE_NAMES
MISSING = -1


def _event_name(record: Mapping[str, Any]) -> str:
    value = record.get("type") or record.get("event", "")
    if not isinstance(value, str):
        return ""
    name = value.strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "erase_stroke": "erase",
        "eraser_stroke": "erase",
        "eraser": "erase",
        "undo": "back",
        "pageback": "page_back",
        "flip_back": "page_back",
        "flip_page_back": "page_back",
        "question_jump": "jump_question",
        "jump_to_question": "jump_question",
        "request_help": "help",
        "help_requested": "help",
        "help_button": "help",
        "tap": "touch",
        "pagechange": "page_change",
        "page_turn": "page_change",
        "scrolling": "scroll",
    }
    return aliases.get(name, name)


def _is_point(record: Mapping[str, Any]) -> bool:
    if "end" in record and not ("x" in record and "y" in record):
        return False
    if "t" not in record or "x" not in record or "y" not in record:
        return False
    name = _event_name(record)
    if name in ("point", "stroke_point"):
        return True
    return "n" in record or "s" in record or "stroke" in record


def _time(record: Mapping[str, Any]) -> int:
    value = record.get("t")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("每条事件必须包含数值型 t（毫秒）")
    if not math.isfinite(value):
        raise ValueError("事件 t 必须是有限数值")
    if not float(value).is_integer():
        raise ValueError("事件 t 必须是整数毫秒")
    return int(value)


def load_events(path: str | Path) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    with Path(path).open("r", encoding="utf-8-sig") as source:
        for line_number, line in enumerate(source, 1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as error:
                raise ValueError(f"第 {line_number} 行不是有效 JSON") from error
            if not isinstance(record, dict):
                raise ValueError(f"第 {line_number} 行必须是 JSON 对象")
            if record.get("type") == "meta" or (
                "end" in record and not ("x" in record and "y" in record)
            ):
                continue
            if "t" not in record:
                continue
            _time(record)
            record["_input_order"] = len(events)
            events.append(record)
    return sorted(events, key=lambda item: (_time(item), item["_input_order"]))


def _first(record: Mapping[str, Any], names: Sequence[str]) -> Any:
    for name in names:
        if name in record:
            return record[name]
    return None


def _context_value(record: Mapping[str, Any], names: Sequence[str]) -> Any:
    value = _first(record, names)
    return None if value == "" else value


def _same_context(anchor: Mapping[str, Any], record: Mapping[str, Any]) -> bool:
    for names in (("page", "page_index", "pageNo"), ("question", "question_id", "qid")):
        expected = _context_value(anchor, names)
        actual = _context_value(record, names)
        if expected is not None and actual is not None and expected != actual:
            return False
    return True


def _page(record: Mapping[str, Any]) -> int:
    value = _first(record, ("page", "page_index", "pageNo"))
    try:
        if value is None or isinstance(value, bool):
            return MISSING
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return MISSING


def _stroke_id(record: Mapping[str, Any]) -> Any:
    return _first(record, ("s", "stroke", "stroke_id"))


def _stable_identifier(value: Any) -> Any:
    try:
        hash(value)
        return value
    except TypeError:
        return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _count_strokes(points: Sequence[Mapping[str, Any]]) -> int:
    identifiers = {
        _stable_identifier(_stroke_id(point))
        for point in points
        if _stroke_id(point) is not None
    }
    if identifiers:
        return len(identifiers)
    return MISSING if points else 0


def _mean(values: Iterable[float]) -> float:
    collected = list(values)
    return sum(collected) / len(collected) if collected else MISSING


def _numeric_values(points: Sequence[Mapping[str, Any]], field: str) -> list[float]:
    result: list[float] = []
    for point in points:
        value = point.get(field)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
            result.append(float(value))
    return result


def _speeds(points: Sequence[Mapping[str, Any]]) -> list[float]:
    result: list[float] = []
    ordered = sorted(points, key=_time)
    for before, after in zip(ordered, ordered[1:]):
        elapsed = _time(after) - _time(before)
        coordinates = (before.get("x"), before.get("y"), after.get("x"), after.get("y"))
        if elapsed <= 0 or not all(
            isinstance(value, (int, float)) and math.isfinite(value) for value in coordinates
        ):
            continue
        distance = math.hypot(float(after["x"]) - float(before["x"]), float(after["y"]) - float(before["y"]))
        result.append(distance * 1_000 / elapsed)
    return result


def _event_count(
    events: Sequence[Mapping[str, Any]], names: set[str], start: int, end: int
) -> int:
    return sum(1 for event in events if start <= _time(event) <= end and _event_name(event) in names)


def _erase_stroke_count(events: Sequence[Mapping[str, Any]], start: int, end: int) -> int:
    erasures = [
        event
        for event in events
        if start <= _time(event) <= end and _event_name(event) == "erase"
    ]
    identifiers = [_stroke_id(event) for event in erasures]
    explicit = {
        _stable_identifier(identifier) for identifier in identifiers if identifier is not None
    }
    anonymous = sum(identifier is None for identifier in identifiers)
    return len(explicit) + anonymous


def _classify_pause(
    pause_start: int,
    pause_end: int,
    duration: int,
    pause_events: Sequence[Mapping[str, Any]],
    post_events: Sequence[Mapping[str, Any]],
    contextual_post_points: Sequence[Mapping[str, Any]],
    page_changed: bool,
    question_changed: bool,
) -> tuple[str, float]:
    navigation = page_changed or question_changed or any(
        _event_name(event) in {"page", "page_change", "page_back", "scroll"}
        for event in pause_events
    )
    if navigation:
        return "翻找资料", 0.9
    touch_count = _event_count(pause_events, {"touch"}, pause_start, pause_end)
    if duration > LONG_PAUSE_MS and touch_count == 0:
        return "走神或离开", 0.9
    erase_count = _erase_stroke_count(post_events, pause_end, pause_end + POST_WINDOW_MS)
    back_count = _event_count(
        post_events, {"back", "page_back"}, pause_end, pause_end + POST_WINDOW_MS
    )
    jump_count = _event_count(
        post_events, {"jump_question", "question_change"}, pause_end, pause_end + POST_WINDOW_MS
    )
    help_count = _event_count(post_events, {"help"}, pause_end, pause_end + POST_WINDOW_MS)
    if duration > 8_000 and (erase_count >= 3 or back_count or jump_count or help_count):
        return "卡点", 0.9
    continuation_speeds = _speeds(contextual_post_points)
    if continuation_speeds and sum(
        speed <= 1_500 for speed in continuation_speeds
    ) / len(continuation_speeds) >= 0.5:
        return "正常思考", 0.75
    return "走神或离开", 0.4


def analyze_events(events: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    ordered = sorted(events, key=lambda item: (_time(item), item.get("_input_order", 0)))
    points = [event for event in ordered if _is_point(event)]
    other_events = [event for event in ordered if not _is_point(event)]
    pauses: list[dict[str, Any]] = []
    for before, after in zip(points, points[1:]):
        start, end = _time(before), _time(after)
        duration = end - start
        if duration < PAUSE_MIN_MS:
            continue
        pre_all = [point for point in points if start - PRE_WINDOW_MS <= _time(point) <= start]
        post_all = [point for point in points if end <= _time(point) <= end + POST_WINDOW_MS]
        pre_points = [point for point in pre_all if _same_context(before, point)]
        post_points = [point for point in post_all if _same_context(before, point)]
        pause_events = [event for event in other_events if start < _time(event) < end]
        post_events = [event for event in other_events if end <= _time(event) <= end + POST_WINDOW_MS]
        before_page, after_page = _page(before), _page(after)
        page_changed = (
            before_page != MISSING and after_page != MISSING and before_page != after_page
        )
        before_question = _context_value(before, ("question", "question_id", "qid"))
        after_question = _context_value(after, ("question", "question_id", "qid"))
        question_changed = (
            before_question is not None
            and after_question is not None
            and before_question != after_question
        )
        kind, confidence = _classify_pause(
            start,
            end,
            duration,
            pause_events,
            post_events,
            post_points,
            page_changed,
            question_changed,
        )
        pre_speeds = _speeds(pre_points)
        post_speeds = _speeds(post_points)
        page_changes = _event_count(
            pause_events, {"page", "page_change", "page_back"}, start, end
        ) + int(page_changed)
        scrolls = _event_count(pause_events, {"scroll"}, start, end)
        post_back = _event_count(
            post_events, {"back", "page_back"}, end, end + POST_WINDOW_MS
        )
        post_jumps = _event_count(
            post_events, {"jump_question", "question_change"}, end, end + POST_WINDOW_MS
        )
        post_help = _event_count(post_events, {"help"}, end, end + POST_WINDOW_MS)
        pause_touches = _event_count(pause_events, {"touch"}, start, end)
        ratio = (
            sum(speed <= 1_500 for speed in post_speeds) / len(post_speeds)
            if post_speeds
            else MISSING
        )
        features: dict[str, int | float] = {
            "pause_duration_ms": duration,
            "pre_point_count": len(pre_points),
            "post_point_count": len(post_points),
            "pre_stroke_count": _count_strokes(pre_points),
            "post_stroke_count": _count_strokes(post_points),
            "pre_speed_mean_px_s": _mean(pre_speeds),
            "post_speed_mean_px_s": _mean(post_speeds),
            "pre_pressure_mean": _mean(_numeric_values(pre_points, "p")),
            "post_pressure_mean": _mean(_numeric_values(post_points, "p")),
            "pre_tilt_mean": _mean(_numeric_values(pre_points, "tilt")),
            "post_tilt_mean": _mean(_numeric_values(post_points, "tilt")),
            "post_erase_stroke_count": _erase_stroke_count(
                post_events, end, end + POST_WINDOW_MS
            ),
            "post_back_count": post_back,
            "pause_page_change_count": page_changes,
            "pause_scroll_count": scrolls,
            "post_question_jump_count": post_jumps,
            "post_help_count": post_help,
            "pause_touch_count": pause_touches,
            "post_continuation_ratio": ratio,
            "cross_context_post_point_count": len(post_all) - len(post_points),
        }
        pauses.append(
            {
                "t": start,
                "page": _page(before),
                "kind": kind,
                "conf": confidence,
                "features": features,
            }
        )
    return pauses


def stalls_document(pauses: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "t": int(pause["t"]),
            "page": int(pause["page"]),
            "conf": float(pause["conf"]),
            "kind": str(pause["kind"]),
        }
        for pause in pauses
    ]


def write_features(path: str | Path, pauses: Sequence[Mapping[str, Any]]) -> None:
    with Path(path).open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=CSV_COLUMNS, lineterminator="\n")
        writer.writeheader()
        for index, pause in enumerate(pauses):
            row: dict[str, Any] = {
                "event_id": index,
                "t": pause["t"],
                "page": pause["page"],
                "kind": pause["kind"],
            }
            row.update(pause["features"])
            writer.writerow(row)


def _write_json(path: str | Path, value: Any) -> None:
    with Path(path).open("w", encoding="utf-8", newline="\n") as output:
        json.dump(value, output, ensure_ascii=False, indent=2, allow_nan=False)
        output.write("\n")


def default_weights() -> dict[str, Any]:
    weights = [[0.0] * len(FEATURE_NAMES) for _ in KINDS]

    def set_weight(kind: str, feature: str, value: float) -> None:
        weights[KINDS.index(kind)][FEATURE_NAMES.index(feature)] = value

    set_weight("卡点", "pause_duration_ms", 0.25)
    set_weight("卡点", "post_erase_stroke_count", 1.8)
    set_weight("卡点", "post_back_count", 1.5)
    set_weight("卡点", "post_question_jump_count", 1.5)
    set_weight("卡点", "post_help_count", 1.8)
    set_weight("卡点", "post_continuation_ratio", -0.5)
    set_weight("正常思考", "post_point_count", 0.15)
    set_weight("正常思考", "post_continuation_ratio", 1.2)
    set_weight("正常思考", "post_erase_stroke_count", -0.8)
    set_weight("正常思考", "post_help_count", -1.0)
    set_weight("走神或离开", "pause_duration_ms", 0.5)
    set_weight("走神或离开", "pause_touch_count", -1.2)
    set_weight("走神或离开", "post_point_count", -0.8)
    set_weight("翻找资料", "pause_page_change_count", 1.7)
    set_weight("翻找资料", "pause_scroll_count", 1.7)
    set_weight("翻找资料", "cross_context_post_point_count", 0.3)
    scales = [1.0] * len(FEATURE_NAMES)
    for name, scale in {
        "pause_duration_ms": 10_000.0,
        "pre_speed_mean_px_s": 1_000.0,
        "post_speed_mean_px_s": 1_000.0,
    }.items():
        scales[FEATURE_NAMES.index(name)] = scale
    return {
        "version": 1,
        "model": "explainable_softmax_linear",
        "feature_names": list(FEATURE_NAMES),
        "classes": list(KINDS),
        "scales": scales,
        "bias": [0.0] * len(KINDS),
        "weights": weights,
    }


def infer(
    features: Mapping[str, float] | Sequence[float], model: Mapping[str, Any]
) -> dict[str, Any]:
    if not isinstance(model, Mapping):
        raise ValueError("weights.json 须为 JSON 对象")
    if model.get("version") != 1 or model.get("model") != "explainable_softmax_linear":
        raise ValueError("不支持的 weights.json 版本或模型类型")
    names = model.get("feature_names")
    classes = model.get("classes")
    scales = model.get("scales")
    matrix = model.get("weights")
    biases = model.get("bias")
    if names != list(FEATURE_NAMES) or classes != list(KINDS):
        raise ValueError("weights.json 特征列序或类别顺序不匹配")
    if (
        not isinstance(scales, list)
        or len(scales) != len(names)
        or not isinstance(matrix, list)
        or len(matrix) != len(classes)
        or not isinstance(biases, list)
        or len(biases) != len(classes)
    ):
        raise ValueError("weights.json 模型矩阵维度不正确")
    for scale in scales:
        if (
            isinstance(scale, bool)
            or not isinstance(scale, (int, float))
            or not math.isfinite(scale)
            or scale <= 0
        ):
            raise ValueError("weights.json 中 scale 必须是大于 0 的有限数值")
    for class_index, row in enumerate(matrix):
        if not isinstance(row, list) or len(row) != len(names):
            raise ValueError(f"类别 {classes[class_index]} 的权重维度不正确")
        if any(
            isinstance(weight, bool)
            or not isinstance(weight, (int, float))
            or not math.isfinite(weight)
            for weight in row
        ):
            raise ValueError("weights.json 权重必须是有限数值")
    if any(
        isinstance(bias, bool)
        or not isinstance(bias, (int, float))
        or not math.isfinite(bias)
        for bias in biases
    ):
        raise ValueError("weights.json bias 必须是有限数值")
    if isinstance(features, Mapping):
        values = [features.get(name, MISSING) for name in names]
    else:
        values = list(features)
    if len(values) != len(names):
        raise ValueError(f"推理需要 {len(names)} 维特征，收到 {len(values)} 维")
    logits: list[float] = []
    for class_index, row in enumerate(matrix):
        score = float(biases[class_index])
        for index, raw_value in enumerate(values):
            if raw_value is None or raw_value == MISSING:
                continue
            value = float(raw_value)
            scale = float(scales[index])
            if not math.isfinite(value) or not math.isfinite(scale) or scale <= 0:
                raise ValueError("特征与 scale 必须是有限数值，且 scale 必须大于 0")
            score += value / scale * float(row[index])
        logits.append(score)
    maximum = max(logits)
    exp_scores = [math.exp(score - maximum) for score in logits]
    total = sum(exp_scores)
    probabilities = {kind: exp_scores[index] / total for index, kind in enumerate(classes)}
    best_index = max(range(len(classes)), key=lambda index: (logits[index], -index))
    contributions: list[dict[str, Any]] = []
    for index, raw_value in enumerate(values):
        if raw_value is None or raw_value == MISSING:
            continue
        contribution = float(raw_value) / float(scales[index]) * float(matrix[best_index][index])
        if contribution:
            contributions.append(
                {"feature": names[index], "contribution": contribution}
            )
    contributions.sort(key=lambda item: (-abs(item["contribution"]), item["feature"]))
    return {
        "kind": classes[best_index],
        "probabilities": probabilities,
        "explanation": contributions[:5],
    }


def _question_terms(text: str) -> tuple[set[str], set[str]]:
    latin = {token.lower() for token in re.findall(r"[A-Za-z0-9]{2,}", text)}
    cjk_bigrams: set[str] = set()
    for chunk in re.findall(r"[\u4e00-\u9fff]+", text):
        if len(chunk) == 2:
            cjk_bigrams.add(chunk)
        else:
            cjk_bigrams.update(chunk[index : index + 2] for index in range(len(chunk) - 1))
    return latin, cjk_bigrams


PAGE_MARKER = re.compile(
    r"^\s*(?:\[\[page\s*:\s*(\d+)\]\]|---\s*page\s+(\d+)\s*---|#\s*page\s+(\d+)\s*)$",
    re.IGNORECASE,
)


def _lecture_evidence(question: str, lecture: str) -> list[dict[str, int]]:
    latin, cjk = _question_terms(question)
    if not latin and not cjk:
        return []
    page = 1
    evidence: list[dict[str, int]] = []
    for line_number, line in enumerate(lecture.splitlines(), 1):
        marker = PAGE_MARKER.match(line)
        if marker:
            page = int(next(value for value in marker.groups() if value is not None))
            continue
        line_latin, line_cjk = _question_terms(line)
        latin_match = bool(latin & line_latin)
        cjk_matches = len(cjk & line_cjk)
        cjk_match = cjk_matches >= min(2, len(cjk))
        if latin_match or cjk_match:
            evidence.append({"page": page, "line": line_number})
    return evidence


def build_hints(
    stalls: Sequence[Mapping[str, Any]], question: str, lecture: str
) -> dict[str, Any]:
    levels = {
        "L0": "先停一下，指出你认为最关键的已知条件。",
        "L1": "回看题目中的目标量与已知条件，尝试建立它们之间的关系。",
        "L2": "选择一个可验证的小步骤，写出依据，并检查符号或单位。",
        "L3": "把题目拆成已知、目标和所用关系三部分，逐项核对后继续。",
    }
    evidence = _lecture_evidence(question, lecture)
    return {
        "hints": [
            {
                "t": int(stall["t"]),
                "page": int(stall["page"]),
                "levels": dict(levels),
                "evidence": list(evidence),
            }
            for stall in stalls
            if stall.get("kind") == "卡点"
        ]
    }


def grouped_split_indices(
    group_ids: Sequence[str], test_fraction: float = 0.2, seed: int = 0
) -> tuple[list[int], list[int]]:
    if not 0 < test_fraction < 1:
        raise ValueError("test_fraction 必须在 0 与 1 之间")
    groups = sorted(set(group_ids))
    if len(groups) < 2:
        raise ValueError("按人划分至少需要两名不同参与者")
    shuffled = list(groups)
    random.Random(seed).shuffle(shuffled)
    test_count = max(1, min(len(groups) - 1, round(len(groups) * test_fraction)))
    test_groups = set(shuffled[:test_count])
    train = [index for index, group in enumerate(group_ids) if group not in test_groups]
    test = [index for index, group in enumerate(group_ids) if group in test_groups]
    return train, test


def validate_files(
    features_path: str | Path, stalls_path: str | Path, hints_path: str | Path
) -> None:
    with Path(features_path).open("r", encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        if reader.fieldnames != list(CSV_COLUMNS):
            raise ValueError("features.csv 列名或固定列序不正确")
        previous_time: int | None = None
        for row_number, row in enumerate(reader, 2):
            try:
                timestamp = int(row["t"])
            except (TypeError, ValueError) as error:
                raise ValueError(f"features.csv 第 {row_number} 行 t 不是毫秒整数") from error
            if previous_time is not None and timestamp < previous_time:
                raise ValueError(f"features.csv 第 {row_number} 行 t 非单调递增")
            previous_time = timestamp
            if row["kind"] not in KINDS:
                raise ValueError(f"features.csv 第 {row_number} 行 kind 无效")
            try:
                int(row["page"])
            except (TypeError, ValueError) as error:
                raise ValueError(f"features.csv 第 {row_number} 行 page 必须为整数或 -1") from error
            for name in FEATURE_NAMES:
                try:
                    value = float(row[name])
                except (TypeError, ValueError) as error:
                    raise ValueError(
                        f"features.csv 第 {row_number} 行 {name} 为空或非数值；缺失值须为 -1"
                    ) from error
                if not math.isfinite(value):
                    raise ValueError(f"features.csv 第 {row_number} 行 {name} 必须是有限值")
                if value < 0 and value != MISSING:
                    raise ValueError(f"features.csv 第 {row_number} 行 {name} 的缺失值只能为 -1")
    with Path(stalls_path).open("r", encoding="utf-8") as source:
        stalls = json.load(source)
    if not isinstance(stalls, list):
        raise ValueError("stalls.json 须为 JSON 数组")
    previous_time = None
    for index, stall in enumerate(stalls):
        if not isinstance(stall, dict) or set(stall) != {"t", "page", "conf", "kind"}:
            raise ValueError(f"stalls.json 第 {index + 1} 项字段必须且仅能为 t/page/conf/kind")
        timestamp = stall["t"]
        if isinstance(timestamp, bool) or not isinstance(timestamp, int):
            raise ValueError(f"stalls.json 第 {index + 1} 项 t 必须为毫秒整数")
        if previous_time is not None and timestamp < previous_time:
            raise ValueError(f"stalls.json 第 {index + 1} 项 t 非单调递增")
        previous_time = timestamp
        if stall["kind"] not in KINDS:
            raise ValueError(f"stalls.json 第 {index + 1} 项 kind 无效")
        if isinstance(stall["conf"], bool) or not isinstance(stall["conf"], (int, float)):
            raise ValueError(f"stalls.json 第 {index + 1} 项 conf 必须是数值")
        if not math.isfinite(stall["conf"]) or not 0 <= stall["conf"] <= 1:
            raise ValueError(f"stalls.json 第 {index + 1} 项 conf 须在 0 到 1 之间")
        if isinstance(stall["page"], bool) or not isinstance(stall["page"], int):
            raise ValueError(f"stalls.json 第 {index + 1} 项 page 必须为整数或 -1")
    with Path(hints_path).open("r", encoding="utf-8") as source:
        hint_document = json.load(source)
    if not isinstance(hint_document, dict) or set(hint_document) != {"hints"}:
        raise ValueError("hint.json 须为仅含 hints 的对象")
    if not isinstance(hint_document["hints"], list):
        raise ValueError("hint.json hints 须为数组")
    expected_hints: dict[tuple[int, int], int] = {}
    for stall in stalls:
        if stall["kind"] == "卡点":
            key = (stall["t"], stall["page"])
            expected_hints[key] = expected_hints.get(key, 0) + 1
    actual_hints: dict[tuple[int, int], int] = {}
    for index, hint in enumerate(hint_document["hints"]):
        if not isinstance(hint, dict) or set(hint) != {"t", "page", "levels", "evidence"}:
            raise ValueError(f"hint.json 第 {index + 1} 项字段不正确")
        if (
            isinstance(hint["t"], bool)
            or not isinstance(hint["t"], int)
            or isinstance(hint["page"], bool)
            or not isinstance(hint["page"], int)
        ):
            raise ValueError(f"hint.json 第 {index + 1} 项 t/page 必须为整数")
        key = (hint["t"], hint["page"])
        actual_hints[key] = actual_hints.get(key, 0) + 1
        if not isinstance(hint["levels"], dict) or set(hint["levels"]) != {
            "L0", "L1", "L2", "L3"
        }:
            raise ValueError(f"hint.json 第 {index + 1} 项必须含 L0-L3 四档")
        if any(not isinstance(value, str) or not value.strip() for value in hint["levels"].values()):
            raise ValueError(f"hint.json 第 {index + 1} 项的提示文本不得为空")
        if not isinstance(hint["evidence"], list):
            raise ValueError(f"hint.json 第 {index + 1} 项 evidence 须为数组")
        for evidence in hint["evidence"]:
            if (
                not isinstance(evidence, dict)
                or set(evidence) != {"page", "line"}
                or any(
                    isinstance(evidence[field], bool)
                    or not isinstance(evidence[field], int)
                    or evidence[field] < 1
                    for field in ("page", "line")
                )
            ):
                raise ValueError("hint.json evidence 每项必须是正整数 page/line")
    if actual_hints != expected_hints:
        raise ValueError("hint.json 必须为每个且仅每个卡点提供一组 L0-L3")


def _read_stalls(path: str | Path) -> list[dict[str, Any]]:
    with Path(path).open("r", encoding="utf-8") as source:
        value = json.load(source)
    if not isinstance(value, list):
        raise ValueError("stalls.json 须为 JSON 数组")
    return value


def _cli() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="墨滞 B 线本地规则与特征工具")
    parser.add_argument("--version", action="version", version=VERSION)
    commands = parser.add_subparsers(dest="command", required=True)

    features = commands.add_parser("features", help="从 events.jsonl 生成 features.csv")
    features.add_argument("events")
    features.add_argument("--out", required=True)

    stalls = commands.add_parser("stalls", help="从 events.jsonl 生成 stalls.json")
    stalls.add_argument("events")
    stalls.add_argument("--out", required=True)

    weights = commands.add_parser("weights", help="导出可解释推理权重")
    weights.add_argument("--out", required=True)

    hints = commands.add_parser("hints", help="只用题目与讲义文本生成 hint.json")
    hints.add_argument("--stalls", required=True)
    hints.add_argument("--question-text", required=True)
    hints.add_argument("--lecture-text", required=True)
    hints.add_argument("--out", required=True)

    validate = commands.add_parser("validate", help="校验 CSV、stalls 和 hint 契约")
    validate.add_argument("--features", required=True)
    validate.add_argument("--stalls", required=True)
    validate.add_argument("--hints", required=True)

    inference = commands.add_parser("infer", help="对 features.csv 执行可解释推理")
    inference.add_argument("--weights", required=True)
    inference.add_argument("--features", required=True)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _cli().parse_args(argv)
    try:
        if args.command in {"features", "stalls"}:
            pauses = analyze_events(load_events(args.events))
            if args.command == "features":
                write_features(args.out, pauses)
            else:
                _write_json(args.out, stalls_document(pauses))
        elif args.command == "weights":
            _write_json(args.out, default_weights())
        elif args.command == "hints":
            stalls = _read_stalls(args.stalls)
            question = Path(args.question_text).read_text(encoding="utf-8")
            lecture = Path(args.lecture_text).read_text(encoding="utf-8")
            _write_json(args.out, build_hints(stalls, question, lecture))
        elif args.command == "validate":
            validate_files(args.features, args.stalls, args.hints)
            print("校验通过")
        elif args.command == "infer":
            with Path(args.weights).open("r", encoding="utf-8") as source:
                model = json.load(source)
            with Path(args.features).open("r", encoding="utf-8-sig", newline="") as source:
                reader = csv.DictReader(source)
                if reader.fieldnames != list(CSV_COLUMNS):
                    raise ValueError("features.csv 列名或固定列序不正确")
                for row in reader:
                    values = {name: float(row[name]) for name in FEATURE_NAMES}
                    result = infer(values, model)
                    print(json.dumps({"event_id": row["event_id"], **result}, ensure_ascii=False))
        return 0
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(f"错误：{error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
