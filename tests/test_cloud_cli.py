import base64
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import cloud_cli as cli
import engine


class CloudDraftTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        state, books = root/"data", root/"books"
        patcher = patch.multiple(engine,STATE=state,BOOKS=books,DB=state/"index.sqlite3")
        patcher.start()
        self.addCleanup(patcher.stop)
        engine.init()
        (books/"Public.txt").write_text("Искомый термин и пример.",encoding="utf-8")
        (books/"Other.txt").write_text("Содержимое другой книги.",encoding="utf-8")
        engine.index()
        self.drafts = cli.Drafts()

    def prepare(self, **extra):
        data = {"route":"explain","provider":"codex","data":{"text":"Выделение","before":"@/private/book"}}
        with patch.object(cli,"command_prefix",return_value=["codex"]):
            return self.drafts.prepare({**data,**extra})

    def test_only_confirmed_snapshot_goes_to_cli(self):
        book = next(x for x in engine.inventory()["books"] if x["path"]=="Public.txt")
        with patch.object(cli,"invoke",return_value="Ответ") as invoke:
            snapshot = self.prepare(books=[{"id":book["id"],"signature":book["signature"]}])
            invoke.assert_not_called()
            self.assertIn("Искомый термин",snapshot["prompt"])
            self.assertNotIn("Содержимое другой книги",snapshot["prompt"])
            self.assertIn(r"\u0040/private/book",snapshot["prompt"])
            self.assertEqual(self.drafts.send(snapshot["token"])["text"],"Ответ")
            invoke.assert_called_once_with("codex",snapshot["prompt"],())
            with self.assertRaisesRegex(ValueError,"Предпросмотр устарел"):
                self.drafts.send(snapshot["token"])

    def test_cancellation_consumes_token_without_invoking_provider(self):
        snapshot = self.prepare()
        self.drafts.discard(snapshot["token"])
        with patch.object(cli,"invoke") as invoke:
            with self.assertRaisesRegex(ValueError,"Предпросмотр устарел"):
                self.drafts.send(snapshot["token"])
            invoke.assert_not_called()

    def test_rejects_modified_source_context(self):
        item=engine.retrieval("термин",[],False)["items"][0]
        self.prepare(route="answer",data={"result":{"question":"термин","items":[item]}})
        with self.assertRaisesRegex(ValueError,"Источник изменён"):
            self.prepare(route="answer",data={"result":{"question":"термин","items":[{**item,"body":"Подмена"}]}})

    def test_limit_references_to_prepared_passages(self):
        item=engine.retrieval("термин",[],False)["items"][0]
        snapshot=self.prepare(route="synthesis",data={"result":{"question":"термин","items":[item]},"detail":"full"})
        with patch.object(cli,"invoke",return_value="Тезис [1], сравнение [2]."):
            self.assertEqual(self.drafts.send(snapshot["token"])["answer"],r"Тезис [1], сравнение \[2].")

    def test_native_attachments_are_provider_specific_and_exact(self):
        source=b"%PDF-1.7\nSynthetic fixture"
        file={"name":"Test.pdf","base64":base64.b64encode(source).decode("ascii")}
        with self.assertRaisesRegex(ValueError,"не принимает оригинал"):
            self.prepare(files=[file])
        snapshot=self.prepare(provider="claude",files=[file])
        self.assertIn("Test.pdf",snapshot["prompt"])
        self.assertNotIn(file["base64"],snapshot["prompt"])
        with patch.object(cli,"invoke",return_value="Ответ") as invoke:
            self.drafts.send(snapshot["token"])
        originals=invoke.call_args.args[2]
        self.assertEqual(originals[0].content,source)
        self.assertEqual(originals[0].mime,"application/pdf")

    def test_preferences_do_not_require_any_provider_by_default(self):
        self.assertEqual(set(cli.preferences().values()),{"local"})
        choices={"summary":"grok","explain":"claude","tutor":"local"}
        self.assertEqual(cli.save_preferences({"providers":choices}),choices)
        self.assertEqual(cli.preferences(),choices)


class CloudAdaptersTests(unittest.TestCase):
    def test_env_keeps_account_locations_but_not_api_keys_or_hooks(self):
        with patch.dict(os.environ,{"OPENAI_API_KEY":"ignore","ANTHROPIC_AUTH_TOKEN":"ignore",
                                   "GEMINI_API_KEY":"ignore","XAI_API_KEY":"ignore",
                                   "CODEX_HOME":"/existing","GROK_AUTH_PROVIDER_COMMAND":"ignore"}):
            self.assertEqual(cli.cli_environment("codex")["CODEX_HOME"],"/existing")
            for key in cli.PROVIDERS:
                env=cli.cli_environment(key)
                self.assertNotIn("OPENAI_API_KEY",env)
                self.assertNotIn("ANTHROPIC_AUTH_TOKEN",env)
                self.assertNotIn("GEMINI_API_KEY",env)
                self.assertNotIn("XAI_API_KEY",env)
                self.assertNotIn("GROK_AUTH_PROVIDER_COMMAND",env)

    def test_provider_invocations_use_stdin_or_a_private_prompt_file(self):
        prompt="Russian prompt with attachment names"
        outputs={
            "codex":'{"type":"item.completed","item":{"type":"agent_message","text":"Ответ"}}',
            "claude":'{"result":"Ответ","is_error":false}',
            "gemini":'{"response":"Ответ"}',
            "grok":'{"text":"Ответ"}',
        }
        seen=[]
        def execute(args,cwd,env,*,prompt="",timeout=180):
            seen.append((args,prompt,env))
            key=args[0]
            if key=="codex" and "status" in args:
                return 0,"Logged in using ChatGPT",""
            if key=="claude" and "status" in args:
                return 0,'{"loggedIn":true,"authMethod":"claude.ai"}',""
            if key=="grok":
                prompt=Path(args[args.index("--prompt-file")+1]).read_text(encoding="utf-8")
            self.assertEqual(prompt,"Russian prompt with attachment names")
            self.assertNotIn(prompt,args)
            return 0,outputs[key],""
        with tempfile.TemporaryDirectory() as directory:
            home=Path(directory)
            (home/".gemini").mkdir()
            (home/".gemini"/"settings.json").write_text('{"security":{"auth":{"selectedType":"oauth-personal"}}}')
            with patch.dict(os.environ,{"GEMINI_CLI_HOME":str(home),"GROK_HOME":str(home)}), \
                    patch.object(cli,"command_prefix",side_effect=lambda p:[p.cli]), \
                    patch.object(cli,"run_cli",side_effect=execute):
                for key in outputs:
                    with self.subTest(key=key):
                        self.assertEqual(cli.invoke(key,prompt),"Ответ")
        self.assertEqual(len(seen),6)

    def test_native_attachment_command_preserves_bytes_and_decodes_claude_events(self):
        payload=b"\x89PNG\r\n\x1a\nproduct test"
        attachment=cli.Attachment("Page.png","image/png",payload)
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            args,prompt=cli.invocation("codex",root,"Ask",(attachment,))
            self.assertEqual(Path(args[args.index("--image")+1]).read_bytes(),payload)
            self.assertEqual(prompt,"Ask")
            args,prompt=cli.invocation("claude",root,"Ask",(attachment,))
            self.assertIn("--input-format",args)
            blocks=json.loads(prompt)["message"]["content"]
            self.assertEqual(blocks[0]["text"],"Ask")
            self.assertEqual(base64.b64decode(blocks[1]["source"]["data"]),payload)
        output='{"type":"system","subtype":"init"}\n{"type":"result","is_error":false,"result":"Готово"}'
        self.assertEqual(cli.extract_answer("claude",output),"Готово")


if __name__=="__main__":
    unittest.main()
