import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import brief as b


class Checks(unittest.TestCase):
    def setUp(self):
        self.days, self.items = b.load(b.ROOT/'shop.csv')
        self.items.sort(key=b.priority)
        self.text, _ = b.compose(self.days[-1], self.items)

    def test_reference(self):
        self.assertEqual([x['sku'] for x in self.items if x['main']],
                         ['LAMP', 'VASE', 'MUG', 'TOWEL'])
        self.assertIn('−40%', self.text)
        self.assertIn('2.0 дн.', self.text)
        self.assertEqual(self.text.count('LAMP'), 1)
        self.assertIn('Сверить склад', self.text)

    def test_zero_revenue(self):
        vase = self.items[1]
        self.assertIsNone(vase['ratio'])
        self.assertIn('720 ₽', vase['signals']['waste'])

    def test_exact_limits_and_small_base(self):
        for sku in ('BOX', 'TRAY'):
            self.assertFalse(next(x for x in self.items if x['sku'] == sku)['signals'])

    def test_no_sales(self):
        x = b.analyse('x', [('x', 0, 0, 0, 3)]*2)
        self.assertIsNone(x['cover'])
        self.assertIn('отклонений нет', b.compose(self.days[-1], [x])[0])

    def test_drop_boundary(self):
        x = b.analyse('x', [('x', 10, 100, 0, 100), ('x', 7, 70, 0, 93)])
        self.assertEqual(x['main'], 'drop')

    def test_invalid_export(self):
        rows = (b.ROOT/'shop.csv').read_text().splitlines()
        with TemporaryDirectory() as tmp:
            file = Path(tmp)/'input.csv'
            for bad in [rows + rows[1:2], rows[:-1], rows[:1]+['bad'],
                        [row.replace('2026-10-08', '2026-10-10') for row in rows]]:
                file.write_text('\n'.join(bad))
                with self.assertRaises(ValueError):
                    b.load(file)

    def test_cap(self):
        text, _ = b.compose(self.days[-1], [self.items[0].copy() for _ in range(8)])
        self.assertEqual(text.count('→'), 5)
        self.assertIn('Ещё 3', text)

    @patch('brief.post')
    def test_model_guard(self, post):
        for output in ['не JSON', '[0]', '{"choices":[1]}', '{"choices":[true,0,1,0]}',
                       '{"choices":[2,0,0,0]}', '{"choices":[0,0,0,0],"sales":999}']:
            post.return_value = {'message': {'content': output}}
            self.assertEqual(b.compose(self.days[-1], self.items, 'local')[0], self.text)
        post.side_effect = TimeoutError
        self.assertEqual(b.compose(self.days[-1], self.items, 'local')[0], self.text)

    @patch('brief.post')
    def test_model_can_only_select(self, post):
        post.return_value = {'message': {'content': '{"choices":[1,0,0,0]}'}}
        result, mode = b.compose(self.days[-1], self.items, 'local')
        self.assertEqual(mode, 'Ollama')
        self.assertEqual(result, self.text.replace(*b.ACTIONS['empty']))

    @patch.dict('os.environ', {'TELEGRAM_CHAT_ID':'', 'TELEGRAM_BOT_TOKEN':''})
    @patch('brief.getpass', return_value='1:test')
    @patch('brief.os.urandom', return_value=b'abc')
    @patch('builtins.input', side_effect=['', 'да'])
    @patch('brief.urlopen')
    def test_send(self, request, *_):
        updates = [{'message': {'text':'616263', 'chat':{'type':'private', 'id':42}}}]
        request.return_value.__enter__.return_value.read.side_effect = [
            '{"result":{"username":"demo"}}', json.dumps({'result':updates}), '{"ok":true,"result":{"message_id":7}}']
        self.assertIn('подтвердил', b.telegram(self.text))
        req = request.call_args.args[0]
        self.assertTrue(req.full_url.endswith('/sendMessage'))
        self.assertEqual(json.loads(req.data), {'chat_id':42, 'text':self.text})

    @patch.dict('os.environ', {'TELEGRAM_CHAT_ID':'42', 'TELEGRAM_BOT_TOKEN':'1:test'})
    @patch('brief.post', return_value={'ok':False})
    def test_no_false_success(self, _):
        with self.assertRaises(RuntimeError):
            b.telegram(self.text)

    @patch('brief.sleep')
    @patch('brief.os.urandom', return_value=bytes.fromhex('002ef6'))
    @patch('builtins.input', return_value='')
    @patch('brief.post')
    def test_chat_matching(self, post, *_):
        bot = {'result':{'username':'demo'}}
        def msg(chat):
            return {'message':{'chat':{'id':chat,'type':'private'},'text':' 002EF6 '}}
        post.side_effect = [bot, {'result':[]}, {'result':[msg(42), msg(42)]}]
        self.assertEqual(b.find_chat('mock/'), 42)
        post.side_effect = [bot, {'result':[msg(42), msg(43)]}]
        with self.assertRaisesRegex(ValueError, 'разных чатах'):
            b.find_chat('mock/')
        post.side_effect = [bot] + [{'result':[]}] * 16
        with self.assertRaisesRegex(ValueError, 'Код не найден'):
            b.find_chat('mock/')
