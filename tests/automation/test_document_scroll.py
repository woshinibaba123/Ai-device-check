import unittest
from devicecheck.automation import document_scroll


class DocumentScrollTests(unittest.TestCase):
    def test_current_document_bottom_allows_return(self):
        state={'path':'/portalReport/thirdPartyInformation.html','top':1746.6666,'height':2474,'viewport':728,'modal':False}
        self.assertTrue(document_scroll.confirmed_end(state,'第三方信息共享清单正文的地图SDK条目仍被截断，继续滚动'))
        self.assertFalse(document_scroll.confirmed_end(state,'更多菜单里寻找第三方共享清单入口'))
        self.assertFalse(document_scroll.confirmed_end(dict(state,top=100),'第三方信息共享清单正文'))
        self.assertFalse(document_scroll.confirmed_end(dict(state,modal=True),'第三方信息共享清单正文'))
        self.assertTrue(document_scroll.confirmed_end(dict(state,path='/portalReport/appPermission.html'),'应用权限申请与使用说明正文'))
