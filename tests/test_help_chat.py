import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import help_chat

# Conversational queries and a distinctive part of the expected instruction.
CASES = [
    ('Хочу переместить выделенную фразу в хранилище Obsidian', 'Сохранить путь'),
    ('Куда экспортировать библиографию?', 'Список литературы'),
    ('Где найти мои прошлые поиски?', 'Поиски'),
    ('Как убрать источник из подборки ответов?', 'Исключить из ответа'),
    ('Научи делать карточки для повторения','диагностику'),
    ('Как собрать уже загруженные учебники в новый проект?', 'Сохранить выбор'),
    ('Как добавить книгу из библиотеки в существующую папку?', 'Сохранить состав'),
    ('Как посмотреть английское предложение в переводе?', 'Tab'),
    ('Где получить обзор всех результатов и включить 14B?', 'Сделать саммари'),
    ('Как попросить оценить мой ответ?', 'Проверить решение'),
    ('Как сохранить заметку в Obsidian?', 'Сохранить путь'),
    ('Как подключить Claude?', 'claude auth login'),
    ('Как создать проект из выбранных книг?', 'Сохранить выбор'),
    ('Как проверить своё решение у репетитора?', 'Проверить решение'),
    ('Как увидеть оригинал переводимого предложения?', 'Tab'),
    ('Где взять саммари по источникам?', 'Сделать саммари'),
    ('Как подготовиться к сессии?', 'диагностику'),
    ('Хочу добавить закладку', 'Добавить закладку'),
    ('Как сохранить текст в цитаты?', 'В цитаты'),
    ('Как читать PDF?', 'Читать'),
    ('Как объяснить фрагмент?', 'Объяснить'),
    ('Как отключить отправку данных в облако?', 'облак'),
    ('Где скачать список литературы?', 'Список литературы'),
    ('Как создать резервную копию?', 'books'),
    ('Как перевести абзац из книги?', 'Перевести отрывок'),
    ('Как удалить папку, не удаляя книги?', 'Удалить папку'),
    ('Как выбрать оркестратор?', 'Подбор моделей'),
    ('Где посмотреть историю моих вопросов?', 'Поиски'),
    ('Как найти только в одной книге?', 'Только'),
    ('Как подключить смысловой поиск?', 'смысловой индекс'),
    ('Как тренироваться перед экзаменом?', 'Экзамен'),
    ('Как запустить Полку?', 'Start.cmd'),
    ('Хочу почитать в темноте, как поменять фон?', 'Чёрный'),
    ('Как ограничить поиск выбранными файлами?', 'Снять выбор'),
    ('Как заглянуть в журнал генерации?', 'Показать журнал'),
]


class HelpTests(unittest.TestCase):
    def test_manual(self):
        titles=set()
        for title,keys,answer in help_chat.sections():
            self.assertNotIn(title,titles)
            self.assertGreater(len(keys),1)
            self.assertTrue(answer.strip())
            titles.add(title)
        self.assertGreaterEqual(len(titles),40)

    def test_input(self):
        for value in [None,{},' ','a'*501]:
            with self.assertRaises(ValueError):
                help_chat.ask(value)

    def test_offline_catalog(self):
        with patch.object(help_chat,'load',side_effect=FileNotFoundError):
            with self.assertRaises(ValueError):
                help_chat.ask('Как читать?')
            self.assertTrue(help_chat.catalog()['articles'])

    @unittest.skipUnless((help_chat.ROOT/'models/potion/model.safetensors').exists(),'needs local potion weights')
    def test_questions(self):
        for question,expected in CASES:
            with self.subTest(question=question):
                results=help_chat.ask(question)['articles']
                self.assertTrue(results,question)
                self.assertIn(expected,results[0]['text'],results[0]['title'])

    @unittest.skipUnless((help_chat.ROOT/'models/potion/model.safetensors').exists(),'needs local potion weights')
    def test_no_match(self):
        for q in ['Как приготовить борщ?','Какой прогноз погоды?','Сколько будет два плюс два?','!!!']:
            self.assertEqual(help_chat.ask(q)['articles'],[],q)


if __name__=='__main__':
    unittest.main()
