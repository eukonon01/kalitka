import copy
import json
import re
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from evaluation.common import read_records
from evaluation.docx_text import docx_text
from evaluation.evaluate import evaluate
from evaluation.validate import validate_dataset


def entity(text, value, label, object_id, offset=0):
    start = text.index(value, offset)
    return {"start": start, "end": start + len(value), "label": label, "entity_id": object_id, "text": value}


def fixture():
    text = "👤 Анна: a@example.com. К оплате 100 ₽. Анне отправлен ответ."
    entities = [entity(text, "Анна", "PERSON", "p1"), entity(text, "a@example.com", "EMAIL", "e1"), entity(text, "Анне", "PERSON", "p1")]
    money = text.index("100 ₽")
    row = {"id": "unit_1", "text": text, "split": "test", "entities": entities,
           "preserve": [{"start": money, "end": money + len("100 ₽"), "text": "100 ₽", "kind": "amount"}]}
    return [row], [{"id": "unit_1", "entities": copy.deepcopy(entities)}]


class EvaluationTests(unittest.TestCase):
    def test_exact_match_and_unicode_codepoints(self):
        gold, predictions = fixture()
        self.assertEqual(gold[0]["entities"][0]["start"], 2)
        report = evaluate(gold, predictions)
        self.assertEqual(report["overall"]["tp"], 3)
        self.assertEqual(report["overall"]["f1"], 1)
        self.assertEqual(report["errors"], [])

    def test_wrong_type_is_false_positive_and_false_negative(self):
        gold, predictions = fixture()
        predictions[0]["entities"][1]["label"] = "ADDRESS"
        report = evaluate(gold, predictions)
        self.assertEqual((report["overall"]["tp"], report["overall"]["fp"], report["overall"]["fn"]), (2, 1, 1))
        self.assertAlmostEqual(report["overall"]["f1"], 2 / 3)

    def test_partial_span_does_not_count_as_exact_match(self):
        gold, predictions = fixture()
        item = predictions[0]["entities"][0]
        item["end"] -= 1
        item.pop("text")
        report = evaluate(gold, predictions)
        self.assertEqual(report["overall"]["tp"], 2)
        self.assertEqual(report["overall"]["fp"], 1)
        self.assertEqual(report["overall"]["fn"], 1)

    def test_empty_prediction_is_valid_and_has_zero_recall(self):
        gold, _ = fixture()
        report = evaluate(gold, [{"id": "unit_1", "entities": []}])
        self.assertEqual(report["overall"]["recall"], 0)
        self.assertEqual(report["overall"]["fn"], 3)
        self.assertFalse(report["thresholds_passed"])

    def test_missing_sample_cannot_silently_improve_metrics(self):
        gold, _ = fixture()
        with self.assertRaisesRegex(ValueError, "Нет результатов"):
            evaluate(gold, [])

    def test_duplicate_prediction_rejected(self):
        gold, predictions = fixture()
        predictions[0]["entities"].append(copy.deepcopy(predictions[0]["entities"][0]))
        with self.assertRaisesRegex(ValueError, "дублирующаяся"):
            evaluate(gold, predictions)

    def test_unknown_sample_rejected(self):
        gold, predictions = fixture()
        predictions[0]["id"] = "wrong"
        with self.assertRaisesRegex(ValueError, "Неизвестный"):
            evaluate(gold, predictions)

    def test_offsets_must_not_be_booleans(self):
        gold, predictions = fixture()
        predictions[0]["entities"][0]["start"] = True
        with self.assertRaisesRegex(ValueError, "границы"):
            evaluate(gold, predictions)

    def test_nonmatching_text_rejected(self):
        gold, predictions = fixture()
        predictions[0]["entities"][0]["text"] = "другое имя"
        with self.assertRaisesRegex(ValueError, "не соответствует"):
            evaluate(gold, predictions)

    def test_overlap_rejected(self):
        gold, predictions = fixture()
        predictions[0]["entities"].append({"start": 2, "end": 4, "label": "PERSON"})
        with self.assertRaisesRegex(ValueError, "пересекающиеся"):
            evaluate(gold, predictions)

    def test_empty_gold_sample_with_false_positive(self):
        text = "Код детали 79001234567."
        gold = [{"id": "negative", "text": text, "entities": [], "split": "test", "preserve": [{"start": 11, "end": 22, "text": "79001234567", "kind": "product_code"}]}]
        predictions = [{"id": "negative", "entities": [{"start": 11, "end": 22, "label": "PHONE"}]}]
        report = evaluate(gold, predictions)
        self.assertEqual(report["overall"]["fp"], 1)
        self.assertEqual(report["negative_examples"]["with_false_positives"], 1)
        self.assertEqual(report["protected_fragments"]["intersected_by_predictions"], 1)

    def test_linking_accepts_different_id_names(self):
        gold, predictions = fixture()
        for item in predictions[0]["entities"]:
            item["entity_id"] = {"p1": "client_77", "e1": "mail_12"}[item["entity_id"]]
        report = evaluate(gold, predictions)
        self.assertEqual(report["linking"]["pair_metrics"]["tp"], 1)
        self.assertEqual(report["linking"]["pair_metrics"]["f1"], 1)

    def test_split_repeated_person_is_linking_error(self):
        gold, predictions = fixture()
        predictions[0]["entities"][2]["entity_id"] = "another_person"
        report = evaluate(gold, predictions)
        self.assertEqual(report["linking"]["pair_metrics"]["fn"], 1)
        self.assertEqual(report["overall"]["f1"], 1)

    def test_linking_is_optional_and_is_not_invented(self):
        gold, predictions = fixture()
        for item in predictions[0]["entities"]:
            item.pop("entity_id")
        report = evaluate(gold, predictions)
        self.assertFalse(report["linking"]["available"])
        self.assertIsNone(report["linking"]["pair_metrics"])

    def test_wrong_split_is_rejected(self):
        gold, predictions = fixture()
        with self.assertRaisesRegex(ValueError, "пуста"):
            evaluate(gold, predictions, "dev")

    def test_json_and_jsonl_loading(self):
        gold, _ = fixture()
        with tempfile.TemporaryDirectory() as d:
            for suffix, content in [("json", json.dumps(gold, ensure_ascii=False)), ("jsonl", json.dumps(gold[0], ensure_ascii=False) + "\n")]:
                path = Path(d) / ("sample." + suffix)
                path.write_text(content, encoding="utf-8")
                self.assertEqual(read_records(path), gold)

    def test_empty_file_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "empty.jsonl"
            path.write_text("", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "пуст"):
                read_records(path)

    def test_cli_failure_and_report_files(self):
        gold, predictions = fixture()
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "gold.json").write_text(json.dumps(gold, ensure_ascii=False), encoding="utf-8")
            predictions[0]["entities"] = []
            (d / "pred.json").write_text(json.dumps(predictions), encoding="utf-8")
            result = subprocess.run([sys.executable, "-m", "evaluation.evaluate", "--gold", str(d / "gold.json"), "--predictions", str(d / "pred.json"), "--output", str(d / "report"), "--require-thresholds"], capture_output=True, text=True)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertEqual({p.name for p in (d / "report").iterdir()}, {"metrics.json", "metrics.csv", "errors.csv"})

    def test_corpus_meets_case_requirements(self):
        report = validate_dataset(Path(__file__).resolve().parents[1])
        self.assertEqual(report["status"], "valid")
        self.assertEqual(report["dataset_version"], "1.1")
        self.assertEqual(report["examples"], 300)
        self.assertEqual(report["files"], 30)
        self.assertEqual(report["file_formats"], {"docx": 15, "txt": 15})
        self.assertEqual(report["stats"]["test"]["examples"], 100)
        self.assertTrue(all(v >= 50 for v in report["stats"]["test"]["distinct_entities"].values()))

    def test_docx_text_matches_record_and_skips_metadata(self):
        root = Path(__file__).resolve().parents[1]
        rows = {r["id"]: r for r in read_records(root / "data/dataset.jsonl")}
        docx_files = sorted((root / "data/files").glob("*.docx"))
        self.assertEqual(len(docx_files), 15)
        for path in docx_files:
            with zipfile.ZipFile(path) as archive:
                core = archive.read("docProps/core.xml").decode("utf-8")
            creator = re.search(r"<dc:creator>(.*?)</dc:creator>", core).group(1)
            text = docx_text(path)
            self.assertEqual(text, rows[path.stem]["text"])
            self.assertNotIn("Kalitka", text)
            self.assertTrue(creator)

    def test_snils_values_have_valid_checksum(self):
        from baseline.regex_detector import snils_valid
        rows = read_records(Path(__file__).resolve().parents[1] / "data/dataset.jsonl")
        values = [e["text"] for r in rows for e in r["entities"] if e["entity_id"].endswith(":snils")]
        self.assertEqual(len(values), 60)
        self.assertTrue(all(snils_valid(v) for v in values))


if __name__ == "__main__":
    unittest.main()
