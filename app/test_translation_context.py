import threading
import unittest
from unittest.mock import patch, MagicMock
from translation_context import dialogue_override
from subtitle_engine import translate_texts


class ContextTests(unittest.TestCase):
    def test_greetings_do_not_invent_time_of_day(self):
        for lang,text in [('ar','مرحبا.'),('fr','Bonjour!'),('cs','Dobrý den.'),
                          ('pl','Dzień dobry.'),('hr','Dobar dan.'),('ur','السلام علیکم۔')]:
            self.assertEqual(dialogue_override([text],0,lang,'vi'),'Xin chào.')

    def test_long_sentences_and_explicit_morning_are_not_replaced(self):
        for lang,text in [('he','אנחנו רוצים שלום.'),('uk','Вітаю з днем народження!'),
                          ('fr','Bonjour, je cherche la gare.'),('ar','صباح الخير')]:
            self.assertIsNone(dialogue_override([text],0,lang,'vi'))
        self.assertIsNone(dialogue_override(['Bonjour'],0,'fr','en'))

    def test_ambiguous_context_and_review(self):
        self.assertEqual(dialogue_override(['Вітаю.','З днем народження!'],0,'uk','vi'),'Chúc mừng.')
        self.assertEqual(dialogue_override(['שלום.','לא עוד מלחמה.'],0,'he','vi'),'Hòa bình.')
        log=MagicMock()
        self.assertEqual(dialogue_override(['שלום.','תודה.'],0,'he','vi',log),'Xin chào.')
        log.assert_called_once()

    def test_old_cache_cannot_restore_wrong_greeting(self):
        cache=MagicMock(); cache.get.return_value='hòa bình.'
        with patch('requests.get',side_effect=AssertionError('No network needed')):
            self.assertEqual(translate_texts(['שלום.'],'he','vi',cache=cache)[0],['Xin chào.'])

    def test_local_path_uses_same_context_rules(self):
        from local_translation import LocalTranslator
        local=LocalTranslator.__new__(LocalTranslator)
        local.tokenizer=MagicMock()
        local._generate=MagicMock(side_effect=AssertionError('No generation needed'))
        result=local.translate(['Bonjour.'],'fr','vi',lambda p:None,threading.Event())
        self.assertEqual(result[0],['Xin chào.'])


if __name__=='__main__': unittest.main()
