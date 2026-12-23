import io,unittest
from PIL import Image,ImageDraw
from devicecheck.automation import home_entry

class HomeEntryTests(unittest.TestCase):
    def fixture(self,count=3):
        im=Image.new('RGB',(1080,2400),'white');draw=ImageDraw.Draw(im)
        for x in (130,400,670)[:count]:draw.rounded_rectangle((x,840,x+105,945),radius=30,fill=(40,180,240))
        out=io.BytesIO();im.save(out,format='PNG')
        rows=[{'text':name,'confidence':1,'x':i/4+.02,'y':.97,'width':.2,'height':.02} for i,name in enumerate(home_entry.LABELS['fr']['footer'])]
        rows += [{'text':'Magasins à','confidence':1,'x':.32,'y':.405,'width':.2,'height':.02},
                 {'text':'proximité','confidence':1,'x':.33,'y':.43,'width':.18,'height':.02}]
        return out.getvalue(),rows

    def test_wrapped_caption_binds_the_icon_not_the_transparent_gap(self):
        png,rows=self.fixture();point=home_entry.choose(png,'fr',rows)
        self.assertIsNotNone(point);self.assertLess(point['center'][1],945)
        self.assertAlmostEqual(point['center'][0],452.5,delta=3)

    def test_wrong_locale_or_missing_home_context_does_not_click(self):
        png,rows=self.fixture()
        self.assertIsNone(home_entry.choose(png,'en',rows))
        self.assertIsNone(home_entry.choose(png,'fr',rows[1:]))
        png,rows=self.fixture(count=2)
        self.assertIsNone(home_entry.choose(png,'fr',rows))

    def test_caption_text_is_required_even_with_blue_icons(self):
        png,rows=self.fixture();rows[-1]['text']='other store'
        self.assertIsNone(home_entry.choose(png,'fr',rows))

if __name__=='__main__':unittest.main()
