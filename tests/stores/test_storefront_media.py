import io
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

from devicecheck.stores import storefront_media


class StorefrontMediaTests(unittest.TestCase):
    def test_fixture_is_located_without_selecting_other_photos(self):
        frame=Image.new('RGB',(1080,2400),'white')
        frame.paste(storefront_media.fixture().resize((240,240)),(60,840))
        output=io.BytesIO()
        frame.save(output,'PNG')
        self.assertEqual(storefront_media.fixture_center(output.getvalue()),(180,960))

        frame.paste(storefront_media.fixture().resize((240,240)),(380,840))
        output=io.BytesIO()
        frame.save(output,'PNG')
        self.assertIsNone(storefront_media.fixture_center(output.getvalue()))

    def test_camera_shutter_and_confirmation_require_owned_activity(self):
        explorer=SimpleNamespace(platform='Android', device_id='test', app_package='app.test',
                                 stopped=lambda:False)
        def screen(control):
            return ('<hierarchy><node package="com.android.camera" resource-id="com.android.camera:id/'
                    +control+'" bounds="[10,20][50,60]"/></hierarchy>')
        explorer.source=Mock(side_effect=[screen('shutter_button'),screen('done_button')])
        camera='com.android.camera/.CameraActivity'
        replies=[(camera,False),(camera,True),(camera,True),('app.test/.Main',False)]
        with patch.object(storefront_media,'AndroidVisual') as adb, patch.object(
                storefront_media,'active_result',side_effect=replies), patch.object(
                storefront_media.hybrid_webview,'WebView') as context, ExitStack() as cleanup:
            context.return_value.__enter__.return_value.js.return_value=True
            self.assertEqual(storefront_media.capture_media(explorer,'camera',cleanup),
                             {'source':'camera','preview_loaded':True})
            self.assertEqual([call.args for call in adb.return_value.tap.call_args_list],[(30,40),(30,40)])

    def test_new_fixture_can_be_found_next_to_an_old_fixture(self):
        colors=((28,128,228),(128,228,28),(228,28,128),(28,228,128))
        frame=Image.new('RGB',(1080,1200),'white')
        frame.paste(storefront_media.fixture().resize((240,240)),(60,200))
        frame.paste(storefront_media.fixture(colors).resize((240,240)),(360,200))
        output=io.BytesIO()
        frame.save(output,'PNG')
        self.assertEqual(storefront_media.fixture_center(output.getvalue(),colors),(480,320))

    def test_timeout_dismissal_only_closes_app_owned_picker(self):
        transport=Mock()
        picker='com.android.providers.media.module/com.android.providers.media.photopicker.PhotoPickerActivity'
        with patch.object(storefront_media,'active_result',side_effect=[(picker,False),(picker,True)]):
            storefront_media.dismiss_media_window(transport,'album')
            transport.run.assert_not_called()
            storefront_media.dismiss_media_window(transport,'album')
        transport.run.assert_called_once_with(['shell','input','keyevent','4'])
