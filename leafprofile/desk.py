"""Case workflow shared by the HTTP routes."""

from uuid import uuid4

from .features import describe
from .geometry import parse_sketch
from .matcher import DIRECTION_CONFLICT, OfflineMatcher, Reference
from .samples import TAXA, trials


class DeskError(ValueError):
    def __init__(self, message, status=400):
        self.status = status
        super().__init__(message)


def title_of(value, fallback):
    if value is None or value == "":
        return fallback
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 80:
        raise DeskError("标题应为 1 至 80 个字符。")
    return value.strip()


class Desk:
    def __init__(self, store, adapter=None):
        self.store = store
        self.adapter = adapter if adapter is not None else OfflineMatcher()

    def bootstrap(self):
        refs = self.store.snapshot()
        return {"taxa": TAXA, "trials": trials(), "reference_count": len(refs), "cases": self.store.cases()}

    def load(self, case_id):
        case = self.store.get_case(case_id)
        if case is None:
            raise DeskError("找不到这张观察稿。", 404)
        return case

    def _answer(self, sketch, refs):
        """Run one orientation for known base-tip drawings, both ends when unknown."""
        if sketch.orientation == "known" or not hasattr(self.adapter, "rank_both"):
            return self.adapter.rank(describe(sketch), refs)
        answer = self.adapter.rank_both(describe(sketch), describe(sketch.reversed()), refs)
        answer["bidirectional"] = True
        return answer

    def analyze(self, case, *, new=False):
        sketch = parse_sketch(case["sketch"])
        refs = self.store.snapshot()
        answer = self._answer(sketch, refs)
        verdict_id = uuid4().hex
        self.store.save_verdict(case, verdict_id, answer, [ref.id for ref in refs], new=new)
        return {**self.load(case["id"]), "active_verdict": verdict_id}

    def submit(self, sketch, title):
        valid = parse_sketch(sketch)
        case = {"id": uuid4().hex, "title": title_of(title, "未命名观察"), "sketch": valid.wire()}
        return self.analyze(case, new=True)

    def rerun(self, case_id):
        return self.analyze(self.load(case_id))

    def confirm_orientation(self, case_id, base):
        """The curator picks which traced end is the real leaf base.

        The outline and veins are untouched; only the base/tip roles change. Every
        measurement derived from the axis is recomputed from this confirmed base, so
        choosing the other end later simply re-runs with a recalibrated scale.
        """
        if type(base) is not int:
            raise DeskError("请指定实际叶基对应的外缘点。")
        case = self.load(case_id)
        sketch = parse_sketch(case["sketch"])
        if base not in (sketch.base, sketch.tip):
            raise DeskError("实际叶基只能在轴的两个已描端点中选择。")
        if sketch.orientation == "known":
            raise DeskError("这张观察稿的基尖方向已确认，无需再选。", 409)
        chosen = sketch if base == sketch.base else sketch.reversed()
        confirmed = type(sketch)(chosen.edge, chosen.base, chosen.tip, chosen.veins, "known")
        wire = confirmed.wire()
        self.store.update_sketch(case, wire)
        return self.analyze({**case, "sketch": wire})

    def enroll(self, case_id, taxon, title):
        if not isinstance(taxon, str) or taxon not in TAXA:
            raise DeskError("请选择展馆内的标本类。")
        case = self.load(case_id)
        sketch = parse_sketch(case["sketch"])
        if sketch.orientation != "known":
            raise DeskError("请先由馆员确认实际叶基，再补录参照。", 409)
        ref = Reference(uuid4().hex, taxon, title_of(title, case["title"]), case["sketch"])
        record, added = self.store.add_reference(ref, case_id)
        if not added and record["taxon"] != taxon:
            raise DeskError("这张观察稿已补录到其他类。", 409)
        return {"reference": record, "added": added, "case": self.load(case_id)}
