import unittest
from unittest.mock import Mock
from devicecheck.auth import password_reset

class PasswordResetTests(unittest.TestCase):
    def test_requires_explicit_value_and_respects_readonly_instruction(self):
        self.assertIsNone(password_reset.explicit_password('安卓屏APP重置密码，查看页面'))
        self.assertIsNone(password_reset.explicit_password('安卓屏APP重置密码，不执行重置，新密码为123456'))
        self.assertEqual(password_reset.explicit_password('安卓屏APP重置密码，重置为「123456」'),'123456')
    def test_missing_form_never_submits(self):
        web=Mock();web.js.return_value=None
        self.assertEqual(password_reset.submit(web,'local-secret')['status'],'blocked')
        self.assertEqual(web.js.call_count,1)
    def test_unique_form_submits_once_without_reporting_password(self):
        web=Mock();web.js.side_effect=[{'ELEMENT':'button'},True]
        result=password_reset.submit(web,'local-secret')
        self.assertEqual(result['status'],'submitted_unconfirmed')
        self.assertEqual(web.js.call_count,2)
        self.assertNotIn('local-secret',str(result))

class JpegResponseTests(unittest.TestCase):
    def test_report_jpeg_is_served_as_image(self):
        import app,threading,urllib.request
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from unittest.mock import patch
        from PIL import Image
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)
        folder=root/'reports'/'50cb70b0ba47'
        folder.mkdir(parents=True)
        Image.new('RGB',(2,2)).save(folder/'blank-transition-2.jpg')
        data_root=patch.object(app,'ROOT',root)
        data_root.start()
        self.addCleanup(data_root.stop)
        server=app.ThreadingHTTPServer(('127.0.0.1',0),app.Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            url='http://127.0.0.1:'+str(server.server_port)+'/reports/50cb70b0ba47/blank-transition-2.jpg'
            with urllib.request.urlopen(url) as response:
                self.assertEqual(response.headers.get_content_type(),'image/jpeg')
                self.assertEqual(response.read(2),b'\xff\xd8')
        finally:server.shutdown();server.server_close();thread.join()
