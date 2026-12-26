import base64
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import cloud_cli as cli
import engine


class CloudDispatchTests(unittest.TestCase):
    def test_partial_copy_and_disk_failure_never_invoke(self):
        import reader
        self.configured(explain="codex")
        item=engine.inventory()["books"][0]
        path=engine.BOOKS/item["path"]
        original=path.read_bytes()
        for disk_error in (False,True):
            class Changed:
                def __enter__(self):
                    self.first=True
                    return self
                def __exit__(self,*args):
                    pass
                def read(self,limit):
                    if self.first:
                        self.first=False
                        return original[:3]
                    if disk_error:
                        raise OSError("no space")
                    if self.first is False:
                        self.first=None
                        return b"other book"
                    return b""
            real_open=Path.open
            def changing(target,*args,**kwargs):
                return Changed() if target==path else real_open(target,*args,**kwargs)
            with patch.object(reader,"book_path",return_value=(item["id"],item["signature"],path)), \
                 patch.object(Path,"open",changing),patch.object(cli,"invoke") as invoke:
                with self.assertRaises(ValueError):
                    self.run_cloud(books=[item])
                invoke.assert_not_called()

    def test_change_and_restore_during_login(self):
        self.configured(explain="codex")
        def changed(*args):
            self.configured(explain="local")
            self.configured(explain="codex")
        with patch.object(cli,"check_account",side_effect=changed),patch.object(cli.subprocess,"Popen") as process:
            with self.assertRaisesRegex(ValueError,"Провайдер"):
                self.run_cloud()
            process.assert_not_called()

    def test_replacement_after_validation_does_not_reach_provider(self):
        import reader
        self.configured(explain="codex")
        original = reader.book_path
        def replace(item):
            book, signature, path = original(item)
            path.write_bytes(b"unexpected replacement")
            return book, signature, path
        with patch.object(reader,"book_path",side_effect=replace), patch.object(cli,"invoke") as invoke:
            with self.assertRaisesRegex(ValueError,"измени"):
                self.run_cloud(books=[engine.inventory()["books"][0]])
            invoke.assert_not_called()

    def test_snapshot_cleanup_and_limit(self):
        book = engine.inventory()["books"][0]
        paths = []
        def read(snapshot,*args):
            paths.append(snapshot)
            (engine.BOOKS/book["path"]).unlink()
            yield "1",snapshot.read_text(encoding="utf8"),1
        with patch.object(cli,"SNAPSHOT_LIMIT",1):
            with self.assertRaises(ValueError):
                cli.book_document(book,10000)
        with patch.object(cli.readers,"read",side_effect=read):
            self.assertTrue(cli.book_document(book,10000)["текст"])
        self.assertFalse(paths[0].parent.exists())
        with self.assertRaises(ValueError):
            cli.book_document(book,10000)

    def test_pdf_snapshot_ignores_old_ocr(self):
        import reader
        path = engine.BOOKS/"sample.pdf"
        path.write_bytes(b"synthetic pdf A")
        with engine.database() as con:
            row = con.execute("SELECT id FROM books LIMIT 1").fetchone()
            signature = engine.digest(path)
            con.execute("UPDATE books SET path=?,signature=? WHERE id=?",(path.name,signature,row[0]))
            con.execute("INSERT INTO reader_recovery VALUES(?,?,?,?,?,?,?)",(signature,1,"old","unexpected stale OCR","test",1,0))
        def pages(snapshot,*args):
            path.write_bytes(b"replacement B")
            yield "1",snapshot.read_text(),1
        with patch.object(reader.reader_ocr,"tesseract_config",return_value=None),patch.object(reader,"pdf_info",return_value=(2,[])),patch.object(cli.readers,"pdf",side_effect=pages):
            result = cli.book_document(dict(id=row[0],signature=signature),10000)
            self.assertEqual(result["текст"],"1\nsynthetic pdf A")
            self.assertIn("1 из 2",result["покрытие"])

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
        self.dispatcher = cli.Dispatcher()

    def configured(self, **choices):
        cli.save_preferences({"providers":{"summary":"local","explain":"local","tutor":"local",**choices}})

    def run_cloud(self, **extra):
        data = {"action":"run","route":"explain","provider":"codex","data":{"text":"Выделение","before":"@/private/book"}}
        with patch.object(cli,"command_prefix",return_value=["codex"]):
            return cli.handle(self.dispatcher,{**data,**extra})

    def test_selected_model_runs_directly_with_only_requested_context(self):
        self.configured(explain="codex")
        book = next(x for x in engine.inventory()["books"] if x["path"]=="Public.txt")
        with patch.object(cli,"invoke",return_value="Ответ") as invoke:
            result = self.run_cloud(books=[{"id":book["id"],"signature":book["signature"]}])
            self.assertEqual(result["text"],"Ответ")
            invoke.assert_called_once()
            provider,prompt,files = invoke.call_args.args
            self.assertEqual(provider,"codex")
            self.assertIn("Искомый термин",prompt)
            self.assertNotIn("Содержимое другой книги",prompt)
            self.assertIn(r"\u0040/private/book",prompt)
            self.assertEqual(files,())

    def test_local_or_changed_provider_cannot_send(self):
        with patch.object(cli,"invoke") as invoke:
            with self.assertRaisesRegex(ValueError,"Провайдер этой задачи изменился"):
                self.run_cloud()
            self.configured(explain="claude")
            with self.assertRaisesRegex(ValueError,"Провайдер этой задачи изменился"):
                self.run_cloud()
            invoke.assert_not_called()

    def test_changed_provider_during_attachment_read_cannot_send(self):
        self.configured(explain="codex")
        def changed(*args):
            self.configured(explain="claude")
            return [],()
        with patch.object(cli,"attachments",side_effect=changed),patch.object(cli,"invoke") as invoke:
            with self.assertRaisesRegex(ValueError,"Провайдер этой задачи изменился"):
                self.run_cloud()
            invoke.assert_not_called()

    def test_rejects_modified_source_context(self):
        self.configured(summary="codex")
        item=engine.retrieval("термин",[],False)["items"][0]
        with patch.object(cli,"invoke") as invoke:
            with self.assertRaisesRegex(ValueError,"Источник изменён"):
                self.run_cloud(route="answer",data={"result":{"question":"термин","items":[{**item,"body":"Подмена"}]}})
            invoke.assert_not_called()

    def test_limit_references_to_supplied_passages(self):
        self.configured(summary="codex")
        item=engine.retrieval("термин",[],False)["items"][0]
        with patch.object(cli,"invoke",return_value="Тезис [1], сравнение [2]."):
            result=self.run_cloud(route="synthesis",data={"result":{"question":"термин","items":[item]},"detail":"full"})
            self.assertEqual(result["answer"],r"Тезис [1], сравнение \[2].")

    def test_native_attachments_are_provider_specific_and_exact(self):
        source=b"%PDF-1.7\nSynthetic fixture"
        file={"name":"Test.pdf","base64":base64.b64encode(source).decode("ascii")}
        self.configured(explain="codex")
        with self.assertRaisesRegex(ValueError,"не принимает оригинал"):
            self.run_cloud(files=[file])
        self.configured(explain="claude")
        with patch.object(cli,"invoke",return_value="Ответ") as invoke:
            self.run_cloud(provider="claude",files=[file])
        _,prompt,originals=invoke.call_args.args
        self.assertIn("Test.pdf",prompt)
        self.assertNotIn(file["base64"],prompt)
        self.assertEqual(originals[0].content,source)
        self.assertEqual(originals[0].mime,"application/pdf")

    def test_preferences_do_not_require_any_provider_by_default(self):
        self.assertEqual(set(cli.preferences().values()),{"local"})
        choices={"summary":"grok","explain":"claude","tutor":"local"}
        self.assertEqual(cli.save_preferences({"providers":choices}),choices)
        self.assertEqual(cli.preferences(),choices)


class CloudAdaptersTests(unittest.TestCase):
    def test_requires_terminal_success(self):
        message = '{"type":"item.completed","item":{"type":"agent_message","text":"Ответ"}}'
        end = '{"type":"turn.completed"}'
        for stream in (message,message+'\n{"type":"error"}\n'+end,message+'\ninvalid\n'+end,
                       message+'\n'+end+'\n'+end,message+'\n'+end+'\n{"type":"turn.failed"}'):
            self.assertFalse(cli.extract_answer("codex",stream))
        self.assertFalse(cli.extract_answer("claude",'{"type":"result","subtype":"error","result":"text"}'))
        self.assertFalse(cli.extract_answer("gemini",'{"response":"x","response":"y"}'))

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
            "codex":'{"type":"item.completed","item":{"type":"agent_message","text":"Ответ"}}\n{"type":"turn.completed"}',
            "claude":'{"type":"result","subtype":"success","result":"Ответ","is_error":false}',
            "gemini":'{"response":"Ответ"}',
            "grok":'{"text":"Ответ"}',
        }
        seen=[]
        def execute(args,cwd,env,*,prompt="",timeout=180,guard=None):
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
        output='{"type":"system","subtype":"init"}\n{"type":"result","subtype":"success","is_error":false,"result":"Готово"}'
        self.assertEqual(cli.extract_answer("claude",output),"Готово")


if __name__=="__main__":
    unittest.main()
