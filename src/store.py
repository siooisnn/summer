from __future__ import annotations

import json
import math
import re
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone, timedelta
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT.parent
DATA_DIR = ROOT / "data"


LAYER_FILENAMES = {
    "lixia": "lixia.md",
    "xiaoman": "xiaoman.md",
    "mangzhong": "mangzhong.md",
}

WEIGHTED_LAYERS = ("xiazhi", "xiaoshu", "rain")
WATERLINE_WEIGHT = 6


@dataclass
class SearchHit:
    source: str
    score: int
    text: str


def cst_today() -> str:
    return datetime.now(timezone(timedelta(hours=8))).date().isoformat()


def read_text(path: Path, default: str = "") -> str:
    if not path.exists():
        return default
    return path.read_text(encoding="utf-8")


def write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return default


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def append_jsonl(path: Path, item: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(item, ensure_ascii=False) + "\n")


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def normalize_query(query: str) -> list[str]:
    query = query.strip().lower()
    parts = re.findall(r"[\w\u4e00-\u9fff]{2,}", query)
    if not parts and query:
        parts = [query]
    grams = []
    chinese = re.sub(r"[^\u4e00-\u9fff]", "", query)
    for i in range(max(0, len(chinese) - 1)):
        grams.append(chinese[i : i + 2])
    return list(dict.fromkeys(parts + grams))


def score_text(text: str, terms: list[str]) -> int:
    lower = text.lower()
    return sum(lower.count(term.lower()) for term in terms)


def compact_text(text: str) -> str:
    return re.sub(r"\s+", "", text.lower())


def parse_date_mentions(query: str) -> list[str]:
    year = cst_today()[:4]
    dates: list[str] = []

    def push(raw_year: str | None, month: str, day: str) -> None:
        yyyy = raw_year or year
        dates.append(f"{yyyy}-{month.zfill(2)}-{day.zfill(2)}")

    for match in re.finditer(r"(20\d{2})-(\d{1,2})-(\d{1,2})", query):
        push(match.group(1), match.group(2), match.group(3))
    for match in re.finditer(r"(?:^|[^\d])(\d{1,2})[.-](\d{1,2})(?:[^\d]|$)", query):
        push(None, match.group(1), match.group(2))
    for match in re.finditer(r"(\d{1,2})月(\d{1,2})日?", query):
        push(None, match.group(1), match.group(2))

    return list(dict.fromkeys(dates))


def parse_due_date(value: str) -> date | None:
    value = str(value or "").strip()
    if not value:
        return None
    match = re.search(r"(20\d{2})[-./](\d{1,2})(?:[-./](\d{1,2}))?", value)
    if not match:
        return None
    year = int(match.group(1))
    month = int(match.group(2))
    day = int(match.group(3) or 1)
    try:
        return date(year, month, day)
    except ValueError:
        return None


class SummerStore:
    def __init__(self, data_dir: Path = DATA_DIR):
        self.data_dir = data_dir

    @staticmethod
    def _slug(title: str, content: str, fallback: str = "memory") -> str:
        raw = title or content[:20]
        return re.sub(r"[^a-zA-Z0-9]+", "-", raw).strip("-").lower()[:40] or fallback

    def _new_item_id(self, layer: str, day: str, title: str, content: str) -> str:
        return f"{layer}-{day}-{self._slug(title, content)}-{uuid.uuid4().hex[:8]}"

    @staticmethod
    def _item_weight(item: dict[str, Any]) -> int:
        try:
            return max(1, min(10, int(item.get("weight") or 5)))
        except (TypeError, ValueError):
            return 5

    @staticmethod
    def _delete_first_by_id(items: list[dict[str, Any]], item_id: str) -> tuple[list[dict[str, Any]], bool]:
        kept: list[dict[str, Any]] = []
        deleted = False
        for item in items:
            if not deleted and item.get("id") == item_id:
                deleted = True
                continue
            kept.append(item)
        return kept, deleted

    def layer_text(self, layer: str) -> str:
        path = self.data_dir / LAYER_FILENAMES[layer]
        return read_text(path)

    def update_layer(self, layer: str, content: str) -> dict[str, Any]:
        if layer not in LAYER_FILENAMES:
            raise ValueError(f"unknown editable layer: {layer}")
        if layer in {"lixia", "xiaoman", "mangzhong"} and not content.strip():
            raise ValueError(f"{layer} cannot be empty")
        path = self.data_dir / LAYER_FILENAMES[layer]
        write_text(path, content.rstrip() + "\n")
        return {"layer": layer, "path": path.name, "bytes": len(content.encode("utf-8"))}

    def snapshot(self) -> dict[str, Any]:
        return {
            "layers": {name: self.layer_text(name) for name in LAYER_FILENAMES},
            "xiazhi": read_json(self.data_dir / "xiazhi.json", []),
            "sunny": self.sunny(),
            "sunny_files": self.sunny_files(),
            "ferry": self.ferry_items(include_expired=True, limit=50),
            "rain": read_json(self.data_dir / "rain.json", []),
            "xiaoshu_recent": self.xiaoshu_recent_days(days=7),
            "xiaoshu_tail": self.xiaoshu_items(limit=200),
            "proposals": self.proposals(include_closed=False),
        }

    def xiazhi_items(self, limit: int = 5, min_weight: int = 6) -> list[dict[str, Any]]:
        items = [
            item
            for item in read_json(self.data_dir / "xiazhi.json", [])
            if self._item_weight(item) >= min_weight
        ]
        now = datetime.now(timezone.utc)

        def item_score(item: dict[str, Any]) -> float:
            state_factor = 0.35 if item.get("state") == "sleeping" else 1.0
            weight = float(item.get("weight") or 5)
            activations = float(item.get("activation_count") or 0)
            last = item.get("last_active") or item.get("date") or cst_today()
            try:
                last_date = datetime.fromisoformat(last).replace(tzinfo=timezone.utc)
            except ValueError:
                try:
                    last_date = datetime.fromisoformat(last + "T00:00:00+00:00")
                except ValueError:
                    last_date = now
            days = max(0.0, (now - last_date).total_seconds() / 86400)
            return state_factor * weight * math.pow(activations + 1, 0.25) * math.exp(-0.03 * days)

        return sorted(items, key=item_score, reverse=True)[:limit]

    def sunny(self) -> dict[str, Any]:
        return read_json(self.data_dir / "sunny.json", {"days": []})

    def sunny_files(self) -> list[dict[str, Any]]:
        return read_json(self.data_dir / "sunny_files.json", [])

    def rain_items(self, include_closed: bool = False) -> list[dict[str, Any]]:
        items = read_json(self.data_dir / "rain.json", [])
        if include_closed:
            filtered = items
        else:
            filtered = [item for item in items if item.get("status") != "closed"]

        def sort_key(item: dict[str, Any]) -> tuple[int, date, str]:
            due_date = parse_due_date(str(item.get("due") or ""))
            return (0 if due_date else 1, due_date or date.max, str(item.get("title") or ""))

        return sorted(filtered, key=sort_key)

    def list_below_waterline(self) -> dict[str, Any]:
        sources = {
            "xiazhi": read_json(self.data_dir / "xiazhi.json", []),
            "xiaoshu": load_jsonl(self.data_dir / "xiaoshu.jsonl"),
            "rain": read_json(self.data_dir / "rain.json", []),
        }
        items: list[dict[str, Any]] = []
        by_layer: dict[str, int] = {}
        for layer in WEIGHTED_LAYERS:
            below = []
            for item in sources[layer]:
                weight = self._item_weight(item)
                if weight < WATERLINE_WEIGHT:
                    below.append({**item, "layer": layer, "weight": weight})
            by_layer[layer] = len(below)
            items.extend(below)
        return {
            "waterline": WATERLINE_WEIGHT,
            "count": len(items),
            "by_layer": by_layer,
            "items": items,
            "note": "weight < 6 的条目不会被视为稳定核心；review 后可用 update_item 提权。",
        }

    def layer_stats(self) -> dict[str, Any]:
        xiazhi = read_json(self.data_dir / "xiazhi.json", [])
        xiaoshu = load_jsonl(self.data_dir / "xiaoshu.jsonl")
        rain = read_json(self.data_dir / "rain.json", [])
        ferry = read_json(self.data_dir / "ferry.json", [])
        sea = self.sunny_files()
        weighted = {"xiazhi": xiazhi, "xiaoshu": xiaoshu, "rain": rain}
        below = {
            layer: sum(1 for item in items if self._item_weight(item) < WATERLINE_WEIGHT)
            for layer, items in weighted.items()
        }
        return {
            "lixia": {"count": int(bool(self.layer_text("lixia").strip()))},
            "xiaoman": {"count": int(bool(self.layer_text("xiaoman").strip()))},
            "mangzhong": {"count": int(bool(self.layer_text("mangzhong").strip()))},
            "xiazhi": {"count": len(xiazhi), "below_waterline": below["xiazhi"]},
            "xiaoshu": {"count": len(xiaoshu), "below_waterline": below["xiaoshu"]},
            "rain": {"count": len(rain), "below_waterline": below["rain"]},
            "ferry": {"count": len(ferry)},
            "sea": {"count": len(sea)},
        }

    def waterline_summary(self) -> str:
        stats = self.layer_stats()
        low_core = [
            item
            for item in read_json(self.data_dir / "xiazhi.json", [])
            if self._item_weight(item) < WATERLINE_WEIGHT
        ]
        core_names = "、".join(
            str(item.get("title") or item.get("id") or "未命名").replace("\n", " ")[:30]
            for item in low_core
        ) or "无"
        return (
            "水位统计｜"
            f"立夏 {stats['lixia']['count']}｜小满 {stats['xiaoman']['count']}｜芒种 {stats['mangzhong']['count']}｜"
            f"夏至 {stats['xiazhi']['count']}（<6: {stats['xiazhi']['below_waterline']}）｜"
            f"小暑 {stats['xiaoshu']['count']}（<6: {stats['xiaoshu']['below_waterline']}）｜"
            f"rain {stats['rain']['count']}（<6: {stats['rain']['below_waterline']}）｜"
            f"ferry {stats['ferry']['count']}｜sea {stats['sea']['count']}｜"
            f"换窗死线下的核心记忆：{core_names}"
        )

    def rain_line(self, item: dict[str, Any]) -> str:
        due_raw = str(item.get("due") or "")
        due_date = parse_due_date(due_raw)
        due = f"｜due {due_raw}" if due_raw else ""
        marker = ""
        if due_date:
            days_left = (due_date - date.fromisoformat(cst_today())).days
            if 0 <= days_left <= 30:
                marker = f"｜临近 {days_left} 天"
            elif days_left < 0:
                marker = "｜已过期"
        return f"- [{item.get('id', '')}] {item.get('title', '')}{due}{marker}：{item.get('content', '')}"

    def ferry_items(self, include_expired: bool = False, limit: int = 3) -> list[dict[str, Any]]:
        items = read_json(self.data_dir / "ferry.json", [])
        now = datetime.now(timezone(timedelta(hours=8)))
        selected: list[tuple[bool, dict[str, Any]]] = []
        for item in items:
            expires_at = str(item.get("expires_at") or "")
            expired = False
            if expires_at:
                try:
                    expires_dt = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
                    if expires_dt.tzinfo is None:
                        expires_dt = expires_dt.replace(tzinfo=timezone(timedelta(hours=8)))
                    expired = expires_dt < now
                except ValueError:
                    expired = False
            if include_expired or not expired:
                selected.append((expired, item))
        selected.sort(
            key=lambda entry: str(entry[1].get("created_at") or entry[1].get("date") or ""),
            reverse=True,
        )
        # Active handoffs stay at the top. Expired handoffs remain available as
        # history, but sink below the active 24-hour window.
        selected.sort(key=lambda entry: entry[0])
        items = [item for _, item in selected]
        return items[: max(1, min(50, int(limit or 3)))]

    def add_ferry(self, content: str, title: str = "", source: str = "manual", ttl_hours: int = 24) -> dict[str, Any]:
        content = content.strip()
        if not content:
            raise ValueError("ferry content cannot be empty")
        now_dt = datetime.now(timezone(timedelta(hours=8)))
        ttl = max(1, min(168, int(ttl_hours or 24)))
        item = {
            "id": self._new_item_id("ferry", now_dt.date().isoformat(), title, content),
            "date": now_dt.date().isoformat(),
            "created_at": now_dt.isoformat(),
            "expires_at": (now_dt + timedelta(hours=ttl)).isoformat(),
            "title": title.strip() or content[:30],
            "content": content,
            "source": source,
            "ttl_hours": ttl,
        }
        # Ferry expiry controls wake visibility only. It must never prune the
        # stored handoff history when a new item is written.
        items = read_json(self.data_dir / "ferry.json", [])
        items.append(item)
        items.sort(key=lambda row: str(row.get("created_at") or row.get("date") or ""))
        write_json(self.data_dir / "ferry.json", items)
        return item

    def xiaoshu_items(self, limit: int = 5) -> list[dict[str, Any]]:
        return load_jsonl(self.data_dir / "xiaoshu.jsonl")[-limit:]

    def xiaoshu_recent_entries(self, limit: int = 7) -> list[dict[str, Any]]:
        rows = [row for row in load_jsonl(self.data_dir / "xiaoshu.jsonl") if str(row.get("content") or row.get("title") or "").strip()]
        seen: set[str] = set()
        result: list[dict[str, Any]] = []
        for row in reversed(rows):
            title = str(row.get("title") or "").strip()
            content = self._clean_xiaoshu_content(str(row.get("content") or ""))
            key = re.sub(r"\s+", "", f"{row.get('date', '')}|{title}|{content}")
            if key in seen:
                continue
            seen.add(key)
            result.append({**row, "title": title, "content": content})
            if len(result) >= max(1, min(50, int(limit or 7))):
                break
        return result

    def xiaoshu_expiring_entries(self, window: int = 7, limit: int = 3) -> list[dict[str, Any]]:
        window_items = self.xiaoshu_recent_entries(limit=max(1, int(window or 7)))
        count = max(1, min(20, int(limit or 3)))
        expiring = list(reversed(window_items))[:count]
        return expiring

    def proposals(self, include_closed: bool = False) -> list[dict[str, Any]]:
        items = read_json(self.data_dir / "proposals.json", [])
        if include_closed:
            return items
        return [item for item in items if item.get("status") == "pending"]

    def propose_memory(
        self,
        content: str,
        layer: str = "xiaoshu",
        title: str = "",
        source: str = "manual",
        weight: int = 5,
        tags: list[str] | None = None,
        due: str = "",
    ) -> dict[str, Any]:
        if layer not in {"xiazhi", "xiaoshu", "rain"}:
            raise ValueError(f"unknown proposal layer: {layer}")
        content = content.strip()
        if not content:
            raise ValueError("proposal content cannot be empty")
        now = cst_today()
        item = {
            "id": self._new_item_id("proposal", now, title, content),
            "date": now,
            "status": "pending",
            "layer": layer,
            "title": title.strip() or content[:30],
            "content": content,
            "source": source,
            "weight": max(1, min(10, int(weight or 5))),
            "due": due.strip(),
            "tags": list(tags or []),
        }
        items = read_json(self.data_dir / "proposals.json", [])
        items.append(item)
        write_json(self.data_dir / "proposals.json", items)
        return item

    def commit_proposal(self, proposal_id: str, patch: dict[str, Any] | None = None) -> dict[str, Any]:
        path = self.data_dir / "proposals.json"
        proposals = read_json(path, [])
        patch = patch or {}
        for proposal in proposals:
            if proposal.get("id") != proposal_id:
                continue
            if proposal.get("status") != "pending":
                raise ValueError(f"proposal is not pending: {proposal_id}")
            merged = {**proposal, **{k: v for k, v in patch.items() if k in {"layer", "title", "content", "weight", "tags", "due"}}}
            item = self.remember(
                content=str(merged.get("content") or ""),
                layer=str(merged.get("layer") or "xiaoshu"),
                title=str(merged.get("title") or ""),
                source=f"proposal:{proposal_id}",
                weight=int(merged.get("weight") or 5),
                tags=list(merged.get("tags") or []),
                due=str(merged.get("due") or ""),
            )
            proposal.update(merged)
            proposal["status"] = "committed"
            proposal["committed_date"] = cst_today()
            proposal["committed_item_id"] = item.get("id")
            write_json(path, proposals)
            return {"proposal": proposal, "item": item}
        raise KeyError(proposal_id)

    def discard_proposal(self, proposal_id: str) -> dict[str, Any]:
        path = self.data_dir / "proposals.json"
        proposals = read_json(path, [])
        for proposal in proposals:
            if proposal.get("id") == proposal_id:
                proposal["status"] = "discarded"
                proposal["discarded_date"] = cst_today()
                write_json(path, proposals)
                return proposal
        raise KeyError(proposal_id)

    def read_xiaoshu_by_date(self, query: str) -> dict[str, Any]:
        dates = parse_date_mentions(query)
        rows = load_jsonl(self.data_dir / "xiaoshu.jsonl")
        hits = [row for row in rows if str(row.get("date") or "") in dates]
        return {"dates": dates, "items": hits, "count": len(hits)}

    def read_layer(
        self,
        layer: str,
        limit: int = 50,
        min_weight: int = 1,
        date_from: str = "",
        date_to: str = "",
        include_closed: bool = False,
    ) -> dict[str, Any]:
        limit = max(1, min(200, int(limit or 50)))

        def in_range(item: dict[str, Any]) -> bool:
            item_date = str(item.get("date") or "")
            if date_from and item_date and item_date < date_from:
                return False
            if date_to and item_date and item_date > date_to:
                return False
            return True

        if layer in LAYER_FILENAMES:
            return {"layer": layer, "type": "document", "content": self.layer_text(layer), "count": 1}
        if layer == "xiazhi":
            items = [
                item for item in read_json(self.data_dir / "xiazhi.json", [])
                if int(item.get("weight") or 5) >= int(min_weight or 1) and in_range(item)
            ]
            return {"layer": layer, "type": "items", "items": items[:limit], "count": len(items)}
        if layer == "xiaoshu":
            items = [item for item in load_jsonl(self.data_dir / "xiaoshu.jsonl") if in_range(item)]
            items = sorted(items, key=lambda item: str(item.get("date") or ""), reverse=True)
            return {"layer": layer, "type": "items", "items": items[:limit], "count": len(items)}
        if layer == "rain":
            items = self.rain_items(include_closed=include_closed)
            return {"layer": layer, "type": "items", "items": items[:limit], "count": len(items)}
        if layer == "ferry":
            items = self.ferry_items(include_expired=include_closed, limit=limit)
            return {"layer": layer, "type": "items", "items": items[:limit], "count": len(items)}
        if layer in {"sea", "sunny", "sunny_file"}:
            items = self.sunny_files()
            return {"layer": "sea", "type": "items", "items": items[:limit], "count": len(items)}
        raise ValueError(f"unknown layer: {layer}")

    def xiaoshu_recent_days(self, days: int = 7) -> list[dict[str, Any]]:
        rows = load_jsonl(self.data_dir / "xiaoshu.jsonl")
        dated: list[tuple[date, dict[str, Any]]] = []
        for row in rows:
            raw_date = str(row.get("date") or "")
            try:
                parsed = date.fromisoformat(raw_date)
            except ValueError:
                continue
            dated.append((parsed, row))
        if not dated:
            return []
        today = date.fromisoformat(cst_today())
        cutoff = today - timedelta(days=max(1, days) - 1)
        grouped: dict[date, list[dict[str, Any]]] = {}
        for parsed, row in dated:
            if cutoff <= parsed <= today:
                grouped.setdefault(parsed, []).append(row)

        result = []
        for day in sorted(grouped.keys(), reverse=True):
            lines = []
            seen = set()
            for row in grouped[day]:
                title = str(row.get("title") or "").strip()
                content = self._clean_xiaoshu_content(str(row.get("content") or ""))
                if title and content and content.startswith(title):
                    line = f"- {content}"
                elif title and content:
                    line = f"- {title}：{content}"
                else:
                    line = f"- {title or content}"
                key = re.sub(r"\s+", "", line)
                if key in seen:
                    continue
                seen.add(key)
                lines.append(line)
            result.append({"date": day.isoformat(), "title": "小暑日常", "content": "\n".join(lines)})
        return result

    def wake(self, query: str = "", xiazhi_limit: int = 5, include_xiaoshu: bool = False, xiaoshu_limit: int = 7) -> str:
        parts = [
            "# summer wake",
            "",
            "读取顺序：先身份，再底色，再来时路，再近期和未了结，再读小暑最近几篇有内容的条目。",
            self.waterline_summary(),
            "",
            "## 立夏：我们是谁",
            self.layer_text("lixia").strip(),
            "",
            "## 小满：我们是怎样的人",
            self.layer_text("xiaoman").strip(),
            "",
            "## 芒种：来时路",
            self.layer_text("mangzhong").strip(),
            "",
            "## 夏至：稳定后的深刻",
        ]
        for item in self.xiazhi_items(xiazhi_limit):
            parts.append(f"- {item.get('date', '')}｜{item.get('title', '')}：{item.get('content', '')}")

        ferry = self.ferry_items(limit=3)
        if ferry:
            parts += ["", "## ferry / 渡口：跨端临时交接"]
            for item in ferry:
                stamp = str(item.get("created_at") or item.get("date") or "")[:16].replace("T", " ")
                parts.append(f"- {stamp}｜{item.get('title', '')}：{item.get('content', '')}")

        parts += ["", "## rain：未了结的事"]
        for item in self.rain_items():
            parts.append(self.rain_line(item))

        parts += ["", f"## 小暑：最近 {max(1, min(50, int(xiaoshu_limit or 7)))} 篇有内容的条目"]
        recent_xiaoshu = self.xiaoshu_recent_entries(limit=xiaoshu_limit)
        for item in recent_xiaoshu:
            parts.append(f"### {item.get('date', '')}｜{item.get('title', '小暑')}")
            parts.append(str(item.get("content") or "").strip())

        if include_xiaoshu or query:
            hits = self.search(query, limit=5) if query else []
            parts += ["", "## 小暑：按需补充检索"]
            if hits:
                for hit in hits:
                    parts.append(f"- {hit.source}：{hit.text[:220]}")
            elif include_xiaoshu:
                for item in self.xiaoshu_items():
                    parts.append(f"- {item.get('date', '')}：{item.get('content', '')}")

        parts += [
            "",
            "## 回应规则",
            "不要总结这份材料，不要说自己读到了记忆。直接对小姿说话，先认得她，再回应当下。",
            "小暑不是日更任务。有东西压在心上才写，没有就不写；空白的日子本身也是信息。",
        ]
        return "\n".join(parts).strip()

    def expiring(self, window: int = 7, limit: int = 3) -> dict[str, Any]:
        items = self.xiaoshu_expiring_entries(window=window, limit=limit)
        return {
            "window": max(1, int(window or 7)),
            "items": items,
            "count": len(items),
            "note": "这些是当前小暑 wake 窗口里最靠后的条目，适合翻看后决定是否提炼进夏至。",
        }

    def remember(
        self,
        content: str,
        layer: str = "xiazhi",
        title: str = "",
        source: str = "manual",
        weight: int = 5,
        tags: list[str] | None = None,
        due: str = "",
    ) -> dict[str, Any]:
        now = cst_today()
        tags = tags or []
        item_id = self._new_item_id(layer, now, title, content)
        if layer == "xiazhi":
            items = read_json(self.data_dir / "xiazhi.json", [])
            item = {
                "id": item_id,
                "date": now,
                "title": title or content[:30],
                "content": content,
                "source": source,
                "weight": max(1, min(10, int(weight))),
                "activation_count": 0,
                "last_active": now,
                "state": "active",
                "tags": tags,
            }
            items.append(item)
            write_json(self.data_dir / "xiazhi.json", items)
            return item
        if layer == "xiaoshu":
            item = {
                "id": item_id,
                "date": now,
                "title": title or content[:30],
                "content": content,
                "source": source,
                "weight": max(1, min(10, int(weight))),
                "tags": tags,
            }
            append_jsonl(self.data_dir / "xiaoshu.jsonl", item)
            return item
        if layer == "rain":
            items = read_json(self.data_dir / "rain.json", [])
            item = {
                "id": item_id,
                "title": title or content[:30],
                "status": "open",
                "due": due,
                "content": content,
                "source": source,
                "weight": max(1, min(10, int(weight))),
                "tags": tags,
            }
            items.append(item)
            write_json(self.data_dir / "rain.json", items)
            return item
        if layer == "ferry":
            return self.add_ferry(content=content, title=title, source=source, ttl_hours=24)
        if layer == "sunny":
            data = self.sunny()
            days = data.setdefault("days", [])
            days.append({"date": now, "content": content, "source": source})
            data["days"] = days[-3:]
            write_json(self.data_dir / "sunny.json", data)
            return data["days"][-1]
        raise ValueError(f"unknown layer: {layer}")

    def add_sunny_file(self, title: str, content: str, filename: str = "") -> dict[str, Any]:
        now = cst_today()
        item = {
            "id": self._new_item_id("sunny-file", now, filename or title, content),
            "date": now,
            "title": title or filename or content[:30],
            "filename": filename,
            "content": content,
            "source": "upload",
        }
        items = self.sunny_files()
        items.append(item)
        write_json(self.data_dir / "sunny_files.json", items)
        return item

    def update_item(self, layer: str, item_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        allowed = {"title", "content", "weight", "tags", "status", "due", "state"}
        clean = {k: v for k, v in patch.items() if k in allowed}
        if layer == "xiazhi":
            path = self.data_dir / "xiazhi.json"
            items = read_json(path, [])
            for item in items:
                if item.get("id") == item_id:
                    item.update(clean)
                    item["weight"] = self._item_weight(item)
                    write_json(path, items)
                    return item
        if layer == "rain":
            path = self.data_dir / "rain.json"
            items = read_json(path, [])
            for item in items:
                if item.get("id") == item_id:
                    item.update(clean)
                    item["weight"] = self._item_weight(item)
                    write_json(path, items)
                    return item
        if layer == "ferry":
            path = self.data_dir / "ferry.json"
            items = read_json(path, [])
            for item in items:
                if item.get("id") == item_id:
                    item.update({k: v for k, v in patch.items() if k in {"title", "content", "expires_at"}})
                    write_json(path, items)
                    return item
        if layer == "xiaoshu":
            path = self.data_dir / "xiaoshu.jsonl"
            items = load_jsonl(path)
            for item in items:
                if item.get("id") == item_id:
                    item.update(clean)
                    item["weight"] = self._item_weight(item)
                    write_text(path, "\n".join(json.dumps(row, ensure_ascii=False) for row in items) + "\n")
                    return item
        if layer == "sunny_file":
            path = self.data_dir / "sunny_files.json"
            items = self.sunny_files()
            for item in items:
                if item.get("id") == item_id:
                    item.update({k: v for k, v in patch.items() if k in {"title", "content", "filename"}})
                    write_json(path, items)
                    return item
        raise KeyError(item_id)

    def delete_item(self, layer: str, item_id: str) -> dict[str, Any]:
        if layer == "xiazhi":
            path = self.data_dir / "xiazhi.json"
            items = read_json(path, [])
            kept, deleted = self._delete_first_by_id(items, item_id)
            if not deleted:
                raise KeyError(item_id)
            write_json(path, kept)
            return {"deleted": item_id}
        if layer == "rain":
            path = self.data_dir / "rain.json"
            items = read_json(path, [])
            kept, deleted = self._delete_first_by_id(items, item_id)
            if not deleted:
                raise KeyError(item_id)
            write_json(path, kept)
            return {"deleted": item_id}
        if layer == "ferry":
            path = self.data_dir / "ferry.json"
            items = read_json(path, [])
            kept, deleted = self._delete_first_by_id(items, item_id)
            if not deleted:
                raise KeyError(item_id)
            write_json(path, kept)
            return {"deleted": item_id}
        if layer == "xiaoshu":
            path = self.data_dir / "xiaoshu.jsonl"
            items = load_jsonl(path)
            kept, deleted = self._delete_first_by_id(items, item_id)
            if not deleted:
                raise KeyError(item_id)
            write_text(path, "\n".join(json.dumps(row, ensure_ascii=False) for row in kept) + ("\n" if kept else ""))
            return {"deleted": item_id}
        if layer == "sunny_file":
            path = self.data_dir / "sunny_files.json"
            items = self.sunny_files()
            kept, deleted = self._delete_first_by_id(items, item_id)
            if not deleted:
                raise KeyError(item_id)
            write_json(path, kept)
            return {"deleted": item_id}
        raise KeyError(item_id)

    def review_day(self, day: str, content: str) -> dict[str, Any]:
        data = self.sunny()
        days = [d for d in data.get("days", []) if d.get("date") != day]
        days.append({"date": day, "content": content})
        data["days"] = sorted(days, key=lambda x: x.get("date", ""))[-3:]
        write_json(self.data_dir / "sunny.json", data)
        append_jsonl(
            self.data_dir / "xiaoshu.jsonl",
            {
                "id": self._new_item_id("xiaoshu", day, "review", content),
                "date": day,
                "content": content,
                "source": "daily_review",
                "weight": 5,
                "tags": ["daily_review"],
            },
        )
        return data

    def update_rain(self, item_id: str, status: str) -> dict[str, Any]:
        items = read_json(self.data_dir / "rain.json", [])
        for item in items:
            if item.get("id") == item_id:
                item["status"] = status
                write_json(self.data_dir / "rain.json", items)
                return item
        raise KeyError(item_id)

    def search(self, query: str, limit: int = 8) -> list[SearchHit]:
        terms = normalize_query(query)
        if not terms:
            return []
        hits: list[SearchHit] = []
        paths = [
            path
            for path in list(self.data_dir.glob("*.md")) + list(self.data_dir.glob("*.json")) + list(self.data_dir.glob("*.jsonl"))
            if path.name not in {"claude_quotes.md", "xiaoshu_originals.md", "sunny_files.json"}
        ]
        for path in paths:
            text = read_text(path)
            score = score_text(text, terms)
            if score <= 0:
                continue
            hits.append(SearchHit(source=str(path.relative_to(WORKSPACE)), score=score, text=self._snippet(text, terms)))
        return sorted(hits, key=lambda h: h.score, reverse=True)[:limit]

    def search_structured(self, query: str, limit: int = 8) -> dict[str, Any]:
        terms = normalize_query(query)
        dates = parse_date_mentions(query)
        compact_query = compact_text(query)
        chinese_query = re.sub(r"[^\u4e00-\u9fff]", "", query)
        weak_match_threshold = min(5, max(2, len(chinese_query) // 4)) if len(chinese_query) >= 8 else 1
        if not terms and not dates:
            return {"query": query, "results": [], "count": 0}

        results: list[dict[str, Any]] = []

        def add(layer: str, item: dict[str, Any], source: str) -> None:
            title = str(item.get("title") or "")
            content = str(item.get("content") or "")
            item_date = str(item.get("date") or "")
            text = "\n".join([item_date, title, content, " ".join(map(str, item.get("tags") or []))])
            score = score_text(text, terms) if terms else 0
            compact_title = compact_text(title)
            boosted = False
            if compact_query and compact_title and (compact_query in compact_title or compact_title in compact_query):
                score += 100
                boosted = True
            if dates and item_date in dates:
                score += 100
                boosted = True
            if score <= 0 or (not boosted and score < weak_match_threshold):
                return
            results.append({
                "layer": layer,
                "source": source,
                "score": score,
                "id": item.get("id"),
                "date": item_date,
                "title": title,
                "content": content,
            })

        for layer, filename in LAYER_FILENAMES.items():
            content = self.layer_text(layer)
            score = score_text(content, terms)
            if score >= weak_match_threshold:
                results.append({
                    "layer": layer,
                    "source": filename,
                    "score": score,
                    "date": "",
                    "title": layer,
                    "content": self._snippet(content, terms),
                })

        for item in read_json(self.data_dir / "xiazhi.json", []):
            add("xiazhi", item, "xiazhi.json")
        for item in load_jsonl(self.data_dir / "xiaoshu.jsonl"):
            add("xiaoshu", item, "xiaoshu.jsonl")
        for item in read_json(self.data_dir / "rain.json", []):
            add("rain", item, "rain.json")
        for item in read_json(self.data_dir / "ferry.json", []):
            add("ferry", item, "ferry.json")

        results.sort(key=lambda item: (int(item.get("score") or 0), str(item.get("date") or "")), reverse=True)
        limited = results[: max(1, min(50, int(limit or 8)))]
        return {"query": query, "dates": dates, "results": limited, "count": len(results)}

    def clean_search_query(self, query: str) -> dict[str, Any]:
        text = query.strip()
        fragments: list[str] = []
        for match in re.finditer(r"(?:小暑\s*)?碎片\s*(\d{1,3})(?:\s*(?:和|、|,|，|/|及|跟)\s*(\d{1,3}))?", text):
            fragments.append(match.group(1))
            if match.group(2):
                fragments.append(match.group(2))
        fragments = list(dict.fromkeys(fragments))
        if fragments:
            label = f"小暑碎片 {'、'.join(fragments)}"
            expanded = " ".join(f"小暑碎片 {num}" for num in fragments)
            return {"query": expanded, "label": label, "kind": "xiaoshu_fragment", "fragments": fragments}

        dates = parse_date_mentions(text)
        if dates:
            return {"query": " ".join([*dates, "日记 xiaoshu"]), "label": "、".join(dates), "kind": "date", "dates": dates}

        quoted = re.search(r"[“\"']([^“”\"']{2,40})[”\"']", text)
        if quoted:
            value = quoted.group(1)
            return {"query": value, "label": value, "kind": "quoted"}

        compact = re.sub(r"^(逗你了|好了|修好了|再试试|帮我|你|老公|宝宝|小k|看看|搜下|搜索|查一下|查下|翻翻|记不记得|还记得)[，,\s]*", "", text)
        compact = re.sub(r"[？?！!。~～]+", " ", compact).strip()
        label = compact[:28] + ("…" if len(compact) > 28 else "")
        return {"query": compact or text, "label": label or text[:28], "kind": "text"}

    def read_by_ref(self, ref: str, limit: int = 20) -> dict[str, Any]:
        cleaned = self.clean_search_query(ref)
        rows = load_jsonl(self.data_dir / "xiaoshu.jsonl")

        if cleaned.get("kind") == "xiaoshu_fragment":
            wanted = {f"小暑碎片 {num}" for num in cleaned.get("fragments", [])}
            items = [row for row in rows if str(row.get("title") or "").strip() in wanted]
            return {"ref": ref, "cleaned": cleaned, "layer": "xiaoshu", "items": items, "count": len(items)}

        if cleaned.get("kind") == "date":
            result = self.read_xiaoshu_by_date(ref)
            result["ref"] = ref
            result["cleaned"] = cleaned
            result["layer"] = "xiaoshu"
            return result

        layer_aliases = {
            "立夏": "lixia", "lixia": "lixia",
            "小满": "xiaoman", "xiaoman": "xiaoman",
            "芒种": "mangzhong", "mangzhong": "mangzhong",
            "夏至": "xiazhi", "xiazhi": "xiazhi",
            "小暑": "xiaoshu", "xiaoshu": "xiaoshu",
            "rain": "rain", "sea": "sea",
            "渡口": "ferry", "ferry": "ferry",
        }
        for key, layer in layer_aliases.items():
            if key in ref:
                result = self.read_layer(layer, limit=limit, min_weight=1, include_closed=True)
                result["ref"] = ref
                result["cleaned"] = cleaned
                return result

        result = self.search_structured(str(cleaned.get("query") or ref), limit=limit)
        result["ref"] = ref
        result["cleaned"] = cleaned
        return result

    def search_clean(self, query: str, limit: int = 8) -> dict[str, Any]:
        cleaned = self.clean_search_query(query)
        if cleaned.get("kind") in {"xiaoshu_fragment", "date"}:
            return self.read_by_ref(query, limit=limit)
        result = self.search_structured(str(cleaned.get("query") or query), limit=limit)
        result["cleaned"] = cleaned
        return result

    @staticmethod
    def _snippet(text: str, terms: list[str]) -> str:
        lower = text.lower()
        pos = 0
        for term in sorted(terms, key=len, reverse=True):
            found = lower.find(term.lower())
            if found >= 0:
                pos = found
                break
        start = max(0, pos - 120)
        end = min(len(text), pos + 360)
        return re.sub(r"\s+", " ", text[start:end]).strip()

    @staticmethod
    def _clean_xiaoshu_content(text: str) -> str:
        lines = []
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            if stripped.startswith("source:"):
                continue
            if stripped == "---":
                continue
            if re.match(r"^\d{4}-\d{2}-\d{2}｜", stripped):
                continue
            lines.append(stripped)
        return re.sub(r"\s+", " ", "\n".join(lines)).strip()
