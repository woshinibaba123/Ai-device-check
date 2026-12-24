import json
import unittest
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from devicecheck.ai.codebuddy_bridge import checked_plan
from devicecheck.auth import auth_case_setup as setup
from devicecheck.auth.errors import LoginConfirmationTimeout
from devicecheck.cases import case_runner as runner


def screen(*ids):
    return '<hierarchy>'+''.join(f'<node resource-id="{i}"/>' for i in ids)+'</hierarchy>'


class StaffRecoveryTests(unittest.TestCase):
    def test_nickname_plan_and_new_prompt(self):
        plan=json.loads((Path(__file__).resolve().parents[2]/'docs/case-plans/staff-nickname.json').read_text())
        self.assertEqual(checked_plan(plan),plan)
        page=screen('staff-login-nickname','staff-login-next').replace('</hierarchy>','<node text="请输入昵称"/></hierarchy>')
        runner.assert_staff_nickname_required(lambda:page,1,lambda:False,Mock(),Counter())
        with patch.object(runner.time,'monotonic',side_effect=[0,0,2]):
            with self.assertRaises(AssertionError):
                runner.assert_staff_nickname_required(lambda:page,1,lambda:False,Mock(),Counter(['请输入昵称']))

    def test_machine_info_across_scroll(self):
        source=Mock(side_effect=[screen('staff-machine-image','staff-machine-number','staff-machine-model'),
                                 screen('staff-machine-store','staff-machine-address','staff-machine-status')])
        scroll=Mock()
        with patch.object(runner.time,'monotonic',side_effect=[0,1,6,7]):
            runner.assert_staff_machine_info(source,10,lambda:False,Mock(),scroll)
        scroll.assert_called_once()

    def test_back_from_machine_info(self):
        login='<hierarchy><node class="android.widget.EditText" resource-id="login-account"/><node resource-id="login-switch-mode"/></hierarchy>'
        e=SimpleNamespace(app_package='com.example',stopped=lambda:False,tap=Mock(),back=Mock(),
            settled_source=Mock(side_effect=[screen('staff-machine-confirm','staff-machine-model'),login]))
        setup.open_login_by_logout(e,Mock())
        e.back.assert_called_once()
        e.tap.assert_not_called()

    @patch.object(setup,'open_login_by_logout')
    def test_timeout_retries_once_across_cases(self,recover):
        e=SimpleNamespace(stopped=lambda:False,secrets=[],login=Mock(side_effect=LoginConfirmationTimeout('timeout')))
        setup.install_app_logout(e,{},Mock(),Mock(),accounts={'staff':{'account':'test'}})
        for _ in range(2):
            with self.assertRaises(LoginConfirmationTimeout):
                e.prepare_test_case('home','staff')
        with self.assertRaises(setup.ModuleLoginAlreadyBlocked):
            e.prepare_test_case('home','staff')
        self.assertEqual(e.login.call_count,2)
        self.assertEqual(recover.call_count,2)
