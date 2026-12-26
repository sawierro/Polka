import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import selection_tools as tools


class VaultTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        home = Path(temporary.name).resolve()
        self.root = home / "Vault"
        self.root.mkdir()
        state = home / "state"
        state.mkdir()
        patcher = patch.object(tools.engine, "STATE", state)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.vault = tools.vault_config({"path": str(self.root)})["path"]

    def test_preview_uses_vault_conventions_and_keeps_source_and_quote(self):
        notes = self.root / "Статистика"
        notes.mkdir()
        (notes / "Дисперсия.md").write_text(
            "---\ntags:\n  - статистика\n---\n\n# Дисперсия\n\n> [!quote]\n> Цитата\n",
            encoding="utf-8",
        )
        proposal = ('{"title":"Разброс","folder":"Статистика","tags":["статистика","new"],'
                    '"links":["Статистика/Дисперсия","Несуществующая"]}')
        with patch.object(tools, "generate", return_value=proposal):
            preview = tools.preview({
                "vault": self.vault, "title": "Дисперсия", "text": " x + y\n\nδ = 1 ",
                "source": "Книга.pdf · стр. 10–11",
            })
        self.assertEqual(preview["title"], "Разброс")
        self.assertEqual(preview["folder"], "Статистика")
        self.assertIn("tags:\n  - статистика", preview["markdown"])
        self.assertIn("> [!quote]\n>  x + y\n> \n> δ = 1 ", preview["markdown"])
        self.assertIn("> Книга.pdf · стр. 10–11", preview["markdown"])
        self.assertIn("[[Статистика/Дисперсия]]", preview["markdown"])
        self.assertNotIn("Несуществующая", preview["markdown"])
        self.assertNotIn("  - new", preview["markdown"])

    def test_same_name_preserves_existing_file_and_saves_edited_preview(self):
        original = self.root / "Заметка.md"
        original.write_text("старое", encoding="utf-8")
        payload = {"vault": self.vault, "title": "Заметка", "markdown": "правка\n"}
        self.assertEqual(tools.save(payload)["path"], "Заметка (2).md")
        self.assertEqual(original.read_text("utf-8"), "старое")
        self.assertEqual((self.root / "Заметка (2).md").read_text("utf-8"), "правка\n")

    def test_save_rejects_parent_escape_and_stale_vault(self):
        payload = {"vault": self.vault, "title": "Заметка", "markdown": "текст"}
        with self.assertRaises(ValueError):
            tools.save({**payload, "folder": ".."})
        with self.assertRaises(ValueError):
            tools.save({**payload, "title": "../Заметка"})
        tools.vault_config({"path": ""})
        with self.assertRaises(ValueError):
            tools.save(payload)

    @unittest.skipIf(os.name == "nt", "Windows symlinks may require developer mode")
    def test_save_rejects_linked_folder_and_skips_linked_filename(self):
        (self.root / "Ссылка").symlink_to(self.root.parent, target_is_directory=True)
        (self.root / "Заметка.md").symlink_to(self.root.parent / "outside.md")
        payload = {"vault": self.vault, "title": "Заметка", "markdown": "текст"}
        with self.assertRaises(ValueError):
            tools.save({**payload, "folder": "Ссылка"})
        self.assertEqual(tools.save(payload)["path"], "Заметка (2).md")
        self.assertFalse((self.root.parent / "outside.md").exists())

    def test_preview_falls_back_when_model_is_unavailable(self):
        with patch.object(tools, "generate", side_effect=ValueError("offline")):
            result = tools.preview({"vault": self.vault, "text": "цитата", "source": "Вопрос · Qwen"})
        self.assertIn("> цитата", result["markdown"])
        self.assertTrue(result["warning"])

    def test_explanation_passes_selection_separately_and_uses_selected_model(self):
        passage = {"text": "формула", "before": "до", "after": "после", "source": "стр. 1"}
        with patch.object(tools, "generate", return_value="Объяснение") as generate:
            result = tools.explain({**passage, "strong": True})
        self.assertEqual(result, {"text": "Объяснение", "model": tools.engine.STRONG})
        self.assertEqual(generate.call_args.args[2], passage)


if __name__ == "__main__":
    unittest.main()
