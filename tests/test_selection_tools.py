import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import selection_tools as tools


class VaultTests(unittest.TestCase):
    def test_delivery_is_idempotent(self):
        data=dict(vault=self.vault,title='Note',markdown='one',operation='abc')
        self.assertEqual(tools.save(data),tools.save(data))
        with self.assertRaises(ValueError):
            tools.save(dict(data,markdown='other'))
        self.assertEqual(tools.save(dict(data,operation='def'))['path'],'Note (2).md')
        (self.root/'Note.md').write_text('external')
        with self.assertRaises(ValueError):
            tools.save(data)
        self.assertEqual(len(list(self.root.glob('*.md'))),2)

    def test_hidden_candidate_and_empty_proposal_warn(self):
        for i in range(7):
            (self.root/f'N{i}.md').write_text('topic')
        for proposal in ('{}','{"title":"t","folder":"","tags":[],"links":["N5"]}'):
            with patch.object(tools,'generate',return_value=proposal):
                result=tools.preview(dict(vault=self.vault,text='topic',source='book'))
                self.assertTrue(result['warning'])
                self.assertNotIn('[[N5]]',result['markdown'])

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

class ExplanationTests(unittest.TestCase):
    def test_empty_second_pass_preserves_first(self):
        with patch.object(tools,'generate',side_effect=[
            '{"text":"first","needs_more_context":true}',
            '{"text":"","needs_more_context":true}']):
            result=tools.explain(self.passage)
            self.assertEqual(result['text'],'first')
            self.assertTrue(result['warning'])

    def test_reject_string_false(self):
        with patch.object(tools,'generate',return_value='{"text":"x","needs_more_context":"false"}'):
            with self.assertRaises(ValueError):
                tools.explain(self.passage)

    passage = {"text": "формула", "before": "д" * 800, "after": "п" * 1000, "source": "стр. 1"}

    @patch.object(tools, "generate", return_value='{"text":"Объяснение","needs_more_context":false}')
    def test_sufficient_context_uses_selected_model_once(self, generate):
        result = tools.explain({**self.passage, "strong": True})
        self.assertEqual(result["text"], "Объяснение")
        self.assertFalse(result["context_expanded"])
        generate.assert_called_once()
        model, _, context = generate.call_args.args
        self.assertEqual(model, tools.engine.STRONG)
        self.assertEqual(context, {**self.passage, "before": "д" * 650,
                                   "after": "п" * 650, "can_expand": True})

    @patch.object(tools, "generate", side_effect=[
        '{"text":"","needs_more_context":true}',
        '{"text":"Уточнённое объяснение","needs_more_context":false}',
    ])
    def test_model_can_request_larger_context(self, generate):
        result = tools.explain(self.passage)
        self.assertEqual(result["text"], "Уточнённое объяснение")
        self.assertTrue(result["context_expanded"])
        self.assertEqual(generate.call_count, 2)
        self.assertEqual(generate.call_args.args[2], {**self.passage, "can_expand": False})

    @patch.object(tools, "generate", return_value='{"text":"Частичный ответ","needs_more_context":true}')
    def test_context_limit_stops_retries(self, generate):
        result = tools.explain(self.passage)
        self.assertTrue(result["context_expanded"])
        self.assertTrue(result["warning"])
        self.assertEqual(generate.call_count, 2)

        generate.reset_mock()
        result = tools.explain({**self.passage, "before": "до", "after": "после"})
        self.assertFalse(result["context_expanded"])
        self.assertTrue(result["warning"])
        generate.assert_called_once()

    @patch.object(tools, "generate", side_effect=[
        '{"text":"Частичный ответ","needs_more_context":true}', ValueError("Ollama offline"),
    ])
    def test_failed_retry_keeps_first_answer(self, generate):
        result = tools.explain(self.passage)
        self.assertEqual(result["text"], "Частичный ответ")
        self.assertFalse(result["context_expanded"])
        self.assertIn("не завершился", result["warning"])


if __name__ == "__main__":
    unittest.main()
