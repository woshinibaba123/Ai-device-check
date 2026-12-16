import unittest
import socket
from urllib.error import URLError
from unittest.mock import Mock,patch
import app

class TimeoutDiagnosticTests(unittest.TestCase):
    def test_context_timeout_stops_later_requests_on_the_same_job(self):
        for error in (TimeoutError('timed out'),socket.timeout('timed out'),URLError(socket.timeout('timed out'))):
            with self.subTest(error=error):
                opener=Mock();opener.open.side_effect=error
                with patch.object(app.CONTEXT,'context_timeout',None,create=True), \
                        patch.object(app.urllib.request,'build_opener',return_value=opener):
                    for endpoint,method,data in (
                            ('context','POST',{'name':'WEBVIEW_example'}),
                            ('context','POST',{'name':'NATIVE_APP'}),
                            ('source','GET',None)):
                        with self.assertRaisesRegex(app.hybrid_webview.WebViewContextTimeout,'20 秒'):
                            app._request_impl(method,'/session/test/'+endpoint,data)
                opener.open.assert_called_once()
                self.assertEqual(opener.open.call_args.kwargs['timeout'],20)

    def test_timeout_identifies_endpoint_without_payload_or_session(self):
        opener=Mock();opener.open.side_effect=TimeoutError('timed out')
        with patch.object(app.urllib.request,'build_opener',return_value=opener):
            with self.assertRaisesRegex(RuntimeError,r'POST /session/\[session\]/element/\[element\]/click') as result:
                app.raw_request('POST','/session/private-session/element/private-element/click',{'password':'secret'})
        self.assertNotIn('secret',str(result.exception));self.assertNotIn('private-',str(result.exception))
        opener.open.assert_called_once()
