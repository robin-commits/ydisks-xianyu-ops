"""选品快照应完整通过代理，并保留原图和各窗口独立的观测。"""
import io
import json
import unittest
from unittest.mock import Mock

import service


class SelectionResponseTests(unittest.TestCase):
    def test_large_board_preserves_every_window_and_full_publish_images(self):
        images = ['https://example.org/' + 'x' * 100 + str(i) for i in range(9)]
        rows = [dict(item=str(i), title='模拟资料' * 6, images=images, at=999,
                     counts={'want_count': 8}, change={'want_count': {'delta': 3, 'from': 1, 'to': 999}})
                for i in range(600)]
        windows = {'1': rows, '3': [dict(r, change={}) for r in reversed(rows)],
                   '7': [dict(r, rising_sellers=4, change={'want_count': {'delta': -2, 'from': 2, 'to': 999}})
                         for r in rows]}
        ids = {k: [r['item'] for r in v] for k, v in windows.items()}
        heat = dict(windows=windows, history_ids=ids, watched=ids['1'][:20], entry_rows=rows[:10])
        board = dict(heat_history=heat, imports=[dict(r, description='模拟描述' * 100) for r in rows[:100]])
        self.assertGreater(len(json.dumps(board, ensure_ascii=False).encode()), service.RESPONSE_LIMIT)
        payload = service.encode_response(board)
        self.assertLess(len(payload), service.RESPONSE_LIMIT)
        result = json.loads(payload)
        self.assertEqual(result['imports'], board['imports'])
        self.assertEqual(len(rows[0]['images']), 9)
        decoded = result['heat_history']
        for name in ('history_ids', 'watched', 'entry_rows'):
            self.assertEqual(decoded[name], heat[name])
        daily = {r['item']: r for r in decoded['windows']['1']}
        for days, expected in windows.items():
            actual = list(daily.values()) if days == '1' else [
                dict(daily[r['item']], **r) for r in decoded['window_rows'][days]]
            self.assertEqual(actual, [dict(r, images=images[:1]) for r in expected])

    def test_small_board_and_unmatched_items(self):
        heat = dict(windows={'1': [], '3': [dict(item='other', change={})]}, history_ids={'3': ['other']})
        self.assertEqual(json.loads(service.encode_response(dict(heat_history=heat)))['heat_history'], heat)
        self.assertEqual(service.compact_heat(heat)['windows']['3'], heat['windows']['3'])

    def test_oversize_never_sends_partial_success(self):
        handler = Mock(wfile=io.BytesIO())
        service.Handler.answer(handler, 200, {'body': '测' * 800000})
        handler.send_response.assert_called_once_with(502)
        body = handler.wfile.getvalue()
        self.assertLess(len(body), service.RESPONSE_LIMIT)
        self.assertIn('超过传输上限', json.loads(body)['message'])
        handler.send_header.assert_any_call('Content-Length', str(len(body)))
