"""Offline checks for double-column ordering and local-only repairs."""
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import patch
import os
import sys
import tempfile
import threading
import unittest

web = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(web),str(web/"web_lib"),str(web/"word_lib")]
tmp = tempfile.TemporaryDirectory()
os.environ["PADDLE_WORKBENCH_DATA"] = tmp.name
from PIL import Image
import app
import settings_store as prefs
import translate_client as tc
import layout_postprocess as lp
import glossary
from page_merge import NativePages


def block(label, box, content=""):
    return Obj(label=label,bbox=box,content=content,image=None)


class IeeeStress(unittest.TestCase):
    def test_boundary(self):
        self.assertFalse(lp._is_full_width_block([0,0,495,70],460,1000,790))
        self.assertFalse(lp._is_full_width_block([80,0,560,70],500,1000,800))
        self.assertTrue(lp._is_full_width_block([80,0,561,70],500,1000,800))

    def test_scanned_edge(self):
        hist = {("top","manuscript"): [(1,.06,.08),(1,.06,.08)]}
        self.assertFalse(lp.scan_edge_candidates(hist,2))
        hist[("top","manuscript")].append((2,.066,.08))
        candidate = lp.scan_edge_candidates(hist,3)
        blocks = [block("text",[30,y,230,y+15],"Manuscript - 3") for y in (60,108,580)]
        self.assertEqual(lp.filter_page_edge_blocks(blocks,1000,candidate),blocks[1:])

    def test_native_arguments_and_groups(self):
        def merge(pages, **opts):
            self.assertEqual(opts,dict(merge_tables=True,relevel_titles=True,concatenate_pages=False))
            return [dict(parsing_res_list=[Obj(label="table",bbox=[10,20,80,140],global_group_id=0)])
                    for p in pages]
        root = Path(tmp.name)
        (root/"original.pdf").touch()
        proc=NativePages(Obj(restructure_pages=merge))
        proc.processor=object()
        p=dict(width=100,height=150,parsing_res_list=[block("table",[10,20,80,140],"local")])
        self.assertFalse(proc.observe(root/"1.png",p))
        self.assertTrue(proc.observe(root/"2.png",p)["table"])
        self.assertEqual(p["parsing_res_list"][0].content,"local")

    def test_confirmed_grid_and_ambiguity(self):
        rows=[[("td",{},v) for v in "1 2 3 4".split()]]
        self.assertFalse(lp._restore_trailing_column(rows,["1 2 3 4 90%","1 2 3 4 80%"],5))
        self.assertFalse(lp._restore_trailing_column(rows,["1 7 3 4 90%"],5))
        self.assertTrue(lp._restore_trailing_column(rows,["1 2 3 4 99.84%"],5))
        self.assertEqual(rows[0][-1][2],"99.84%")
        hdr=[[("td",{},v) for v in ["$k_{p}$","$k_{1}$","$L_f$","$C_f$","$L_t$"]]]
        lp._verify_header_indices(hdr,["kp ki Lf Cf Lt"])
        self.assertEqual(hdr[0][1][2],"$k_{i}$")

    def test_recovered_cases(self):
        rows=lp._parse_table_rows('<table><tr><td colspan="3">Case 1: X</td></tr>'
            '<tr><td>80%</td><td>1</td><td>2</td></tr><tr><td>90%</td><td>3</td><td>4</td></tr></table>')
        labels={"2":Obj(content="Case 2: Y")}
        lines=["90% 3 4","Case 2: Y","80% 5 6","90% 7 8"]
        lp._restore_case_rows(rows,lines[:-1],labels)
        self.assertEqual(len(rows),3)
        lp._restore_case_rows(rows,lines,labels)
        lp._restore_case_rows(rows,lines,labels)
        self.assertEqual(len(rows),6)
        self.assertEqual(rows[-1][-1][2],"8")

    def test_panels_and_leaks(self):
        seq=[block("chart",[410,120,680,495]),block("figure_title",[515,505,545,526],"(b)"),
             block("chart",[110,130,396,495]),block("figure_title",[235,505,266,526],"(a)"),
             block("figure_title",[100,530,700,560],"Fig. 1. Curves")]
        merged,_=lp._capture_figure_groups(seq,Image.new("RGB",(1000,1200)),1000,1200)
        self.assertEqual([b.label for b in merged],["image","figure_title"])
        self.assertEqual(merged[0].bbox,[110,120,680,526])
        inside=block("display_formula",[120,160,260,170],"$0.1$")
        self.assertEqual(lp.prune_in_figure_leaks(merged+[inside],1000,1200),merged)

    def test_tight_caption_margin(self):
        im=Image.new("RGB",(480,1800),"white")
        for y0,y1 in ((470,487),(493,719),(729,750)):
            im.paste("black",(120,y0,320,y1))
        result=lp._crop_page_region(im,(110,486,345,727),pad=6)
        image=result["img"].convert("L")
        self.assertEqual(image.crop((0,0,image.width,2)).getextrema(),(255,255))
        self.assertEqual(image.crop((0,image.height-2,image.width,image.height)).getextrema(),(255,255))
        self.assertEqual(image.histogram()[0], 200*(719-493))

    def test_optional_formula(self):
        eq=block("display_formula",[15,13,120,128],r"$$\frac{a}{b$$")
        img=Image.new("RGB",(160,180))
        for enabled in (False,True):
            result=lp.fallback_complex_formulas_to_images([eq],160,180,img,allow_complex_fallback=enabled)
            self.assertEqual(result[0].label, "image" if enabled else "display_formula")
        self.assertTrue(app.preferences()["formula_image_fallback"])
        prefs.save({"formula_image_fallback":False},prefs.get()["revision"])
        self.assertFalse(app.preferences()["formula_image_fallback"])

    def test_repair_budget_and_punctuation(self):
        s=Obj(retries=0,saved=[])
        src="Check the configuration. Obtain 8 values."
        zh="检查configuration。获取8个值。"
        with patch.object(tc,"_translate_raw",return_value=("检查配置","stop")) as submit:
            fixed=tc._repair_english_sentence(src,zh,None,threading.Event(),s)
            self.assertEqual(fixed,"检查配置。获取8个值。")
            self.assertEqual(submit.call_count,1)
            self.assertEqual(submit.call_args.args[0],"Check the configuration.")
        with patch.object(tc,"_translate_raw",return_value=("检查配置10。","stop")) as submit:
            self.assertEqual(tc._repair_english_sentence(src,zh,None,threading.Event(),s),zh)
            self.assertEqual(submit.call_count,1)
        self.assertEqual(glossary.refine_translation("Parameters of grid following inverter",
                         "构网型逆变器参数",[]),"跟网型逆变器参数")


if __name__=="__main__":
    unittest.main()
