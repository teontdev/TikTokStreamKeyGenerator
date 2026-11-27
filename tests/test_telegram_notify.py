"""Telegram alerts: transport, token safety, formatters and the agent-side dedupe (spec 001 T10)."""
import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from Libs import telegram_notify as tn
from Libs.accounts import AccountStore
from Libs.stream_agent import TelegramAlerts

TOKEN = '123456:FAKE-TOKEN-abcdef'
NOW = datetime(2026, 11, 27, 12, 0, 0)


def reply(status=200, body=None):
    response = Mock(status_code=status)
    response.json.return_value = body if body is not None else {'ok': True, 'result': {}}
    return response


class TransportTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(tn, 'bot_token', return_value=TOKEN)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_send_posts_to_send_message_with_the_chat(self):
        with patch.object(tn.requests, 'post', return_value=reply()) as post:
            tn.send_message(42, 'hello')
        self.assertTrue(post.call_args.args[0].endswith(f'/bot{TOKEN}/sendMessage'))
        self.assertEqual(post.call_args.kwargs['json']['chat_id'], '42')
        self.assertEqual(post.call_args.kwargs['json']['text'], 'hello')

    def test_long_text_is_clipped(self):
        with patch.object(tn.requests, 'post', return_value=reply()) as post:
            tn.send_message(1, 'x' * 9000)
        self.assertLessEqual(len(post.call_args.kwargs['json']['text']), 4000)

    def test_rate_limit_is_retried_once_after_waiting(self):
        limited = reply(429, {'ok': False, 'description': 'Too Many Requests', 'parameters': {'retry_after': 3}})
        with patch.object(tn.requests, 'post', side_effect=[limited, reply()]) as post, \
                patch.object(tn.time, 'sleep') as sleep:
            tn.send_message(1, 'x')
        self.assertEqual(post.call_count, 2)
        sleep.assert_called_once_with(3.0)

    def test_second_rate_limit_fails_and_wait_is_capped(self):
        limited = reply(429, {'ok': False, 'description': 'Too Many Requests', 'parameters': {'retry_after': 999}})
        with patch.object(tn.requests, 'post', return_value=limited) as post, patch.object(tn.time, 'sleep') as sleep:
            with self.assertRaisesRegex(tn.TelegramError, '429'):
                tn.send_message(1, 'x')
        self.assertEqual(post.call_count, 2)
        sleep.assert_called_once_with(30.0)

    def test_errors_never_contain_the_token_or_url(self):
        failures = [
            tn.requests.ConnectionError(f'HTTPSConnectionPool: /bot{TOKEN}/sendMessage failed'),
            tn.requests.Timeout(f'timeout for https://api.telegram.org/bot{TOKEN}/sendMessage'),
        ]
        for failure in failures:
            with patch.object(tn.requests, 'post', side_effect=failure):
                with self.assertRaises(tn.TelegramError) as raised:
                    tn.send_message(1, 'x')
            self.assertNotIn(TOKEN, str(raised.exception))
            self.assertNotIn('api.telegram.org', str(raised.exception))
            self.assertIsNone(raised.exception.__cause__)
            self.assertTrue(raised.exception.__suppress_context__ or raised.exception.__context__ is None)
        bad = reply(401, {'ok': False, 'description': f'Unauthorized {TOKEN}'})
        with patch.object(tn.requests, 'post', return_value=bad):
            with self.assertRaises(tn.TelegramError) as raised:
                tn.send_message(1, 'x')
        self.assertNotIn(TOKEN, str(raised.exception))
        self.assertIn('401', str(raised.exception))

    def test_async_failure_is_logged_without_the_token(self):
        logged = []
        with patch.object(tn.requests, 'post', side_effect=tn.requests.ConnectionError(TOKEN)), \
                patch.object(tn, 'log_line', side_effect=logged.append), \
                patch.object(tn.threading, 'Thread') as thread:
            tn.send_async(1, 'x')
            thread.call_args.kwargs['target']()
        self.assertEqual(len(logged), 1)
        self.assertNotIn(TOKEN, logged[0])

    def test_recent_chats_are_deduplicated_newest_first(self):
        updates = [
            {'message': {'chat': {'id': 1, 'first_name': 'Old', 'last_name': 'Chat'}}},
            {'message': {'chat': {'id': 2, 'title': 'Group'}}},
            {'edited_message': {'chat': {'id': 1, 'first_name': 'Old'}}},
            {'unrelated': {}},
        ]
        with patch.object(tn.requests, 'post', return_value=reply(body={'ok': True, 'result': updates})):
            self.assertEqual(tn.fetch_recent_chats(), [('1', 'Old'), ('2', 'Group')])


class NoSecretTests(unittest.TestCase):
    def test_updates_request_the_newest_100(self):
        with patch.object(tn, 'bot_token', return_value=TOKEN),                 patch.object(tn.requests, 'post', return_value=reply(body={'ok': True, 'result': []})) as post:
            tn.fetch_recent_chats()
        self.assertEqual(post.call_args.kwargs['json']['offset'], -100)

    def test_no_secret_module_means_not_configured(self):
        with patch.dict(sys.modules, {'_telegram_secret': None}):
            self.assertFalse(tn.is_configured())
            with self.assertRaisesRegex(tn.TelegramError, 'no Telegram bot token'):
                tn.send_message(1, 'x')


class FormatTests(unittest.TestCase):
    def test_violation_message_has_every_line(self):
        text = tn.format_violation_message('Shop A', 'PC1', ['No nudity', 'Spam'], '777', NOW)
        for part in ('VI PHẠM MỚI — Shop A', 'Máy: PC1', 'Thời gian: 2026-11-27 12:00:00', '- No nudity', '- Spam', 'Room: 777'):
            self.assertIn(part, text)

    def test_restricted_and_remote_end_messages(self):
        text = tn.format_restricted_message('Shop A', 'PC1', ['block_status: 1'], NOW)
        self.assertIn('ACCOUNT BỊ HẠN CHẾ — Shop A', text)
        self.assertIn('- block_status: 1', text)
        text = tn.format_remote_end_message('Shop A', 'PC1', '777', 'Room ended', NOW)
        self.assertIn('LIVE BỊ TIKTOK KẾT THÚC — Shop A', text)
        self.assertIn('Room: 777', text)
        self.assertIn('Room ended', text)

    def test_messages_are_clipped(self):
        text = tn.format_violation_message('A', 'H', ['y' * 500] * 40, '1', NOW)
        self.assertLessEqual(len(text), 4000)

    def test_new_violations_skip_sent_and_empty_ids(self):
        records = [{'violation_id': 'a'}, {'violation_id_str': 'b'}, {}, {'punish_info': {'punish_record_id': 'c'}}, 'junk']
        chosen = tn.select_new_violations(records, ['sa', 'sb', 'sx', 'sc'], ['a'])
        self.assertEqual(chosen, [('b', 'sb'), ('c', 'sc')])

    def test_restricted_details(self):
        self.assertIsNone(tn.restricted_details({'raw': {'create_info': {}}}))
        self.assertIsNone(tn.restricted_details({}))
        self.assertIsNone(tn.restricted_details({'raw': {'create_info': {'message': 'error'}}}))
        self.assertEqual(tn.restricted_details({'raw': {'create_info': {'block_status': 0}}}), (False, []))
        restricted, lines = tn.restricted_details({'raw': {'create_info': {'ban_status': {'is_ban': True},
                                                                           'block_status': '2'}}})
        self.assertTrue(restricted)
        self.assertEqual(len(lines), 2)


class AlertsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = AccountStore(str(self.root))
        self.account = self.store.create(label='Shop A')
        self.config = self.root / 'config.json'
        self.set_config(telegram_enabled=True, telegram_chat_id='42')
        self.sent = []
        self.notify = SimpleNamespace(**{name: getattr(tn, name) for name in (
            'select_new_violations', 'restricted_details', 'format_violation_message', 'format_restricted_message',
            'format_remote_end_message', 'hostname')},
            is_configured=lambda: True, send_async=lambda chat, text: self.sent.append((chat, text)))

    def set_config(self, **values):
        self.config.write_text(json.dumps(values))

    def alerts(self):
        return TelegramAlerts(self.store, self.account['id'], str(self.config), room_id=lambda: '777', notify=self.notify)

    def result(self, ids=('v1',), create_info=None):
        return {'active_violation_records': [{'violation_id': i} for i in ids],
                'active_violation_summaries': [f'summary {i}' for i in ids],
                'raw': {'create_info': create_info or {}}}

    def state(self):
        return self.store.load_agent_state(self.account['id'])

    def test_a_violation_is_sent_once_even_across_agent_restarts(self):
        self.alerts().on_safety_result(self.result())
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0][0], '42')
        self.assertIn('Shop A', self.sent[0][1])
        self.assertIn('Room: 777', self.sent[0][1])
        self.assertEqual(self.state()['telegram_notified_violation_ids'], ['v1'])
        self.alerts().on_safety_result(self.result())
        self.assertEqual(len(self.sent), 1)
        self.alerts().on_safety_result(self.result(ids=('v1', 'v2')))
        self.assertEqual(len(self.sent), 2)
        self.assertIn('summary v2', self.sent[1][1])

    def test_alerts_off_sends_nothing_but_remembers_the_ids(self):
        self.set_config(telegram_enabled=False, telegram_chat_id='42')
        self.alerts().on_safety_result(self.result())
        self.assertEqual(self.sent, [])
        self.assertEqual(self.state()['telegram_notified_violation_ids'], ['v1'])
        self.set_config(telegram_enabled=True, telegram_chat_id='42')
        self.alerts().on_safety_result(self.result())
        self.assertEqual(self.sent, [])

    def test_missing_chat_id_or_token_sends_nothing(self):
        self.set_config(telegram_enabled=True, telegram_chat_id='')
        self.alerts().on_remote_end('1', 'x')
        self.set_config(telegram_enabled=True, telegram_chat_id='42')
        self.notify.is_configured = lambda: False
        self.alerts().on_remote_end('1', 'x')
        self.assertEqual(self.sent, [])

    def test_restricted_is_sent_only_on_a_false_to_true_change(self):
        self.alerts().on_safety_result(self.result(ids=(), create_info={}))
        self.assertEqual(self.sent, [])
        restricted = {'block_status': 1}
        self.alerts().on_safety_result(self.result(ids=(), create_info=restricted))
        self.assertEqual(len(self.sent), 1)
        self.assertIn('HẠN CHẾ', self.sent[0][1])
        self.alerts().on_safety_result(self.result(ids=(), create_info=restricted))
        self.alerts().on_safety_result(self.result(ids=(), create_info={}))  # poll without create_info: unknown
        self.assertEqual(len(self.sent), 1)
        self.assertTrue(self.state()['telegram_last_restricted'])
        self.alerts().on_safety_result(self.result(ids=(), create_info={'block_status': 0, 'x': 1}))
        self.assertFalse(self.state()['telegram_last_restricted'])
        self.alerts().on_safety_result(self.result(ids=(), create_info=restricted))
        self.assertEqual(len(self.sent), 2)

    def test_remote_end_names_the_room(self):
        self.alerts().on_remote_end('555', 'TikTok closed it')
        self.assertEqual(len(self.sent), 1)
        self.assertIn('LIVE BỊ TIKTOK KẾT THÚC', self.sent[0][1])
        self.assertIn('Room: 555', self.sent[0][1])

    def test_unreadable_state_skips_the_poll_instead_of_resetting_it(self):
        self.alerts().on_safety_result(self.result())
        with patch('builtins.open', side_effect=PermissionError):
            self.alerts().on_safety_result(self.result(ids=('v1', 'v2')))
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.state()['telegram_notified_violation_ids'], ['v1'])
        Path(self.store.agent_state_path(self.account['id'])).write_text('{broken')
        self.alerts().on_safety_result(self.result())
        self.assertEqual(len(self.sent), 2)  # corrupt file counts as empty so alerts never die for good

    def test_label_falls_back_to_the_account_id_when_the_registry_is_unreadable(self):
        with patch.object(self.store, 'get', side_effect=OSError):
            self.alerts().on_remote_end('1', 'x')
        self.assertIn(self.account['id'], self.sent[0][1])

    def test_only_the_last_200_ids_are_kept(self):
        self.alerts().on_safety_result(self.result(ids=[f'v{i}' for i in range(250)]))
        kept = self.state()['telegram_notified_violation_ids']
        self.assertEqual((len(kept), kept[-1]), (200, 'v249'))


if __name__ == '__main__':
    unittest.main()
