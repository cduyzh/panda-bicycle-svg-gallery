import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import scoring
import server


class ScoringTests(unittest.TestCase):
    def setUp(self):
        self.data = scoring.load_data()
        self.name = next(
            (name for name, review in self.data["reviews"].items()
             if review["rubricVersion"] == self.data["rubricVersion"]),
            next(iter(self.data["reviews"])),
        )

    def test_all_current_works_and_original_control_scores(self):
        result = scoring.audit(self.data)
        self.assertEqual(len(result["scored"]), len(scoring.svg_files()))
        self.assertEqual(result["pending"] + result["stale"] + result["orphaned"], [])
        scores = {name: scoring.score_for(scoring.ROOT / name, self.data) for name in result["scored"]}
        self.assertEqual(sum(score.get("sourceHistory") is not None and score["sourceHistory"]["source"] == "spreadsheet" for score in scores.values()), 15)
        self.assertEqual(sum(score["source"] == "supplemental" for score in scores.values()), len(result["scored"]))
        original = self.data["reviews"]["Sonnet5,5 thinking Max.svg"]["history"][0]
        self.assertEqual(sum(original["scores"].values()), 88)
        self.assertEqual(original["source"], "spreadsheet")
        self.assertTrue(original["sourceRef"])
        buckets = {"0–19": 0, "20–39": 0, "40–59": 0, "60–79": 0, "80–100": 0}
        for score in scores.values():
            total = score["total"]
            bucket = "80–100" if total >= 80 else f"{total // 20 * 20}–{total // 20 * 20 + 19}"
            buckets[bucket] += 1
        self.assertGreaterEqual(sum(count > 0 for count in buckets.values()), 3)
        self.assertEqual(len(server.list_svgs()), len(scoring.svg_files()))
        for item in server.list_svgs():
            self.assertNotEqual(item["family"], "其他")

    def test_level_boundaries_and_real_zero(self):
        criteria = self.data["criteria"]
        for total, label in [(0, "未成立"), (19, "未成立"), (20, "薄弱"),
                             (39, "薄弱"), (40, "部分成立"), (59, "部分成立"),
                             (60, "基本完成"), (79, "基本完成"), (80, "优秀"),
                             (99, "优秀"), (100, "优秀")]:
            remaining = total
            review = self.data["reviews"][self.name]
            for item in criteria:
                review["scores"][item["code"]] = min(remaining, item["max"])
                remaining -= review["scores"][item["code"]]
            score = scoring.score_for(scoring.ROOT / self.name, scoring.validate(self.data))
            self.assertEqual(score["status"], "scored")
            self.assertEqual(score["level"], label)
            self.assertEqual(score["total"], total)

    def test_gpt_prefixed_names_classify_under_gpt_family(self):
        for stem in ("GPT-6.2 Astra Ultra", "GPT-6.2 Sol Ultra", "6 Astra Ultra", "6.1 Sol高"):
            family, _, _ = server.classify_stem(stem)
            self.assertEqual(family, "GPT")
        self.assertEqual(
            server.classify_stem("GPT-6.2 Astra Ultra"),
            ("GPT", "6.2 Astra", "Ultra"),
        )

    def test_new_file_and_changed_content_do_not_inherit_scores(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / self.name
            file.write_text("<svg/>")
            score = scoring.score_for(file, self.data)
            self.assertEqual(score["status"], "stale")
            self.assertNotIn("total", score)
            new = Path(directory) / "新模型 默认.svg"
            new.write_text("<svg/>")
            self.assertEqual(scoring.score_for(new, self.data)["status"], "pending")
        self.data["rubricVersion"] = "older"
        self.assertEqual(scoring.score_for(scoring.ROOT / self.name, self.data)["status"], "stale")

    def test_invalid_inputs_are_rejected(self):
        for value in [None, -1, 13, True, float("nan"), "10", 2.5]:
            data = copy.deepcopy(self.data)
            data["reviews"][self.name]["scores"]["A1"] = value
            with self.assertRaises(ValueError):
                scoring.validate(data)
        data = copy.deepcopy(self.data)
        del data["reviews"][self.name]["scores"]["B4"]
        with self.assertRaises(ValueError):
            scoring.validate(data)
        data = copy.deepcopy(self.data)
        data["criteria"][0]["max"] = 13
        with self.assertRaises(ValueError):
            scoring.validate(data)
        data = copy.deepcopy(self.data)
        review = data["reviews"][self.name]
        review["scores"] = {item["code"]: item["max"] for item in data["criteria"]}
        review["scores"]["C3"] = 4
        with self.assertRaisesRegex(ValueError, "90分以上"):
            scoring.validate(data)
        data = copy.deepcopy(self.data)
        review = data["reviews"][self.name]
        prefix, visual_and_rest = review["comment"].split("视觉审美判断：", 1)
        visual, suffix = visual_and_rest.split("主要扣分项：", 1)
        for marker in data["commentStandard"]["visualStyleMarkers"]:
            visual = visual.replace(marker, "")
        review["comment"] = prefix + "视觉审美判断：" + visual + "主要扣分项：" + suffix
        with self.assertRaisesRegex(ValueError, "模板化程度判断"):
            scoring.validate(data)
        supp_name = next(k for k, v in self.data["reviews"].items() if v["source"] == "supplemental")
        for bad_note in ["复评补充说明", "太短", ""]:
            data = copy.deepcopy(self.data)
            data["reviews"][supp_name]["notes"]["A"] = bad_note
            with self.assertRaises(ValueError):
                scoring.validate(data)
        data = copy.deepcopy(self.data)
        data["reviews"][supp_name]["comment"] = "这是一条很短的评论。"
        with self.assertRaises(ValueError):
            scoring.validate(data)

    def test_apply_requires_evidence_and_preserves_data_on_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            file = root / "新作品.svg"
            file.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 800"/>')
            source = root / "scoring.json"
            scoring.write_json(source, self.data)
            before = source.read_bytes()
            with patch.object(scoring, "ROOT", root), patch.object(scoring, "DATA_PATH", source):
                out = root / "work/review"
                scoring.prepare(self.data, out, [file.name])
                plan = json.loads((out / "capture-plan.json").read_text())
                self.assertEqual(plan["shots"][0]["viewport"], {"width": 1200, "height": 800})
                review_path = out / "review.json"
                review = json.loads(review_path.read_text())
                row = review["reviews"][file.name]
                row["scores"] = {key: 0 for key in row["scores"]}
                row["rubricVersion"] = self.data["rubricVersion"]
                row["comment"] = "技术与物理依据：测试只确认文件可解析，核心运动链仍需评审。视觉审美判断：整体层次简单，主体尚可辨认，模板感较弱且风格表达仍较基础。主要扣分项：缺少实际画面复核与更完整的结构依据。"
                row["reviewer"] = "测试评审"
                row["notes"] = {code: "本测试仅检查更新合同。" for code in "ABCD"}
                scoring.write_json(review_path, review)
                with self.assertRaises(ValueError):
                    scoring.apply_reviews(self.data, review_path)
                self.assertEqual(source.read_bytes(), before)
                for shot in plan["shots"]:
                    shot_file = out / shot["output"]
                    shot_file.parent.mkdir(parents=True, exist_ok=True)
                    shot_file.write_bytes(b"test evidence")
                file.write_text("<svg/>")
                with self.assertRaises(ValueError):
                    scoring.apply_reviews(self.data, review_path)
                self.assertEqual(source.read_bytes(), before)
                file.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 800"/>')
                scoring.apply_reviews(self.data, review_path)
                updated = scoring.load_data()
                self.assertEqual(scoring.score_for(file, updated)["total"], 0)
                self.assertEqual(updated["reviews"][self.name], self.data["reviews"][self.name])


if __name__ == "__main__":
    unittest.main()
