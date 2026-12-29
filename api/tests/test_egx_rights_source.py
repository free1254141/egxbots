"""Official labelled filing evidence, not a headline or market-price guess."""
from copy import deepcopy
from datetime import date
from unittest.mock import patch
import asyncio
import pytest

from api.agentic_chat.rights_issue_evidence import resolve_egx_rights_terms, calculate_verified_rights

TODAY=date(2026,12,29)

# Minimal reproduction of EGX News Center publication 299629 (17 December).
ROW={"code":299629,"isin":"EGS3G231C011","dateStamp":"2026-12-17T13:11:55",
     "headingArabic":"الكابلات الكهربائية المصرية (ELEC.CA) - حق اكتتاب",
     "contentArabic":"كود الترقيم الدولي : EGS3G231C011<br />كود رويترز : ELEC.CA<br />"
      "سعر الاكتتاب : 0.20 جنيهات<br />تاريخ الحق حتى نهاية جلسة تداول يوم : 29/12/2026<br />"
      "تاريخ بداية الاكتتاب : 03/01/2027<br />تاريخ غلق باب الاكتتاب : 01/02/2027<br />"
      "عدد الاسهم قبل الاكتتاب : 3,313,540,373 سهم<br />عدد الاسهم بعد الاكتتاب : 6,563,540,373 سهم<br />"
      "عدد اسهم الزيادة : 3,250,000,000 سهم"}

def page(*rows):
    return {"success":True,"pageNumber":1,"pageSize":50,"totalCount":len(rows),"totalPages":1,"data":list(rows)}

def get(*rows,today=TODAY):
    return resolve_egx_rights_terms("ELEC",today=today,fetch=lambda symbol,day:page(*rows))

def test_real_elec_terms_and_cash_no_portfolio_or_market_price():
    terms=get(ROW); assert terms["status"]=="verified"
    result=calculate_verified_rights(terms,30000,1.633)
    assert result["old_total_cost"]==48990
    assert result["theoretical_added_shares"]==29424.7207
    assert result["whole_shares_floor_example"]==29424
    assert result["subscription_cost_before_fees"]==5884.80
    assert result["new_avg_cost_before_fees_floor_example"]==0.9234
    assert result["terms"]["source_url"]=="https://beta.egx.com.eg/ar/news/299629"
    assert result["terms"]["record_date"]=="2026-12-29"
    assert result["fee_status"]=="not_stated_in_this_notice"
    assert result["eligibility_verified"] is False
    assert result["used_portfolio_position"] is False

@pytest.mark.parametrize("mutation",[
    lambda r:r.update(contentArabic=r["contentArabic"].replace("ELEC.CA","SWDY.CA")),
    lambda r:r.update(isin="EGS3G0Z1C014"),
    lambda r:r.update(contentArabic=r["contentArabic"].replace("6,563,540,373","6,563,540,374")),
    lambda r:r.update(contentArabic=r["contentArabic"].replace("سعر الاكتتاب","سعر تداول حق الاكتتاب")),
    lambda r:r.update(contentArabic=r["contentArabic"].replace("0.20","0")),
    lambda r:r.update(contentArabic=r["contentArabic"]+"<br>سعر الاكتتاب : 0.687 جنيهات"),
    lambda r:r.update(contentArabic=r["contentArabic"].replace("03/01/2027","01/01/2026")),
    lambda r:r.update(dateStamp="2027-01-01T12:00:00"),
    lambda r:r.update(contentArabic="0.687 سعر فتح تداول الحق"),
])
def test_wrong_or_incomplete_source_fail_closed(mutation):
    r=deepcopy(ROW);mutation(r)
    assert get(r)["status"]=="unavailable"

def test_conflicting_active_terms_fail_closed():
    r=deepcopy(ROW);r["code"]=299630;r["contentArabic"]=r["contentArabic"].replace("0.20","0.30")
    assert get(ROW,r)["reason"]=="conflicting_active_terms"

def test_duplicate_consistent_record_is_not_a_conflict():
    assert get(ROW,deepcopy(ROW))["status"]=="verified"

def test_no_results_or_expired():
    assert get()["status"]=="unavailable"
    assert get(ROW,today=date(2027,2,2))["status"]=="unavailable"

def test_pagination_and_network_error_fail_closed():
    partial=page(ROW);partial.update(totalPages=2,totalCount=51)
    assert resolve_egx_rights_terms("ELEC",today=TODAY,fetch=lambda *_:partial)["status"]=="unavailable"
    def fail(*_):raise TimeoutError("private error")
    res=resolve_egx_rights_terms("ELEC",today=TODAY,fetch=fail)
    assert res=={"status":"unavailable","reason":"official_news_unavailable"}

@pytest.mark.parametrize("qty",[None,0,-4,"NaN","inf",10.5,True])
def test_no_assumed_or_fractional_user_shares(qty):
    assert calculate_verified_rights(get(ROW),qty,1.633)["status"]=="needs_input"

def test_unknown_price_produces_no_fabricated_cost():
    result=calculate_verified_rights({"status":"unavailable"},30000,1.633)
    assert result["old_total_cost"]==48990 and "subscription_cost_before_fees" not in result

def test_unknown_avg_does_not_prevent_subscription_cost():
    result=calculate_verified_rights(get(ROW),30000,None)
    assert result["subscription_cost_before_fees"]==5884.8
    assert result["new_avg_cost_before_fees_floor_example"] is None

def test_dispatch_calls_original_source_even_when_wrong_args_supplied():
    from api.agentic_chat.tools_execution import dispatch_tool
    with patch("api.agentic_chat.tools_execution._resolve_symbol_and_market",return_value=("ELEC","EGX")), \
         patch("api.agentic_chat.tools_execution._get_sb",side_effect=AssertionError("no portfolio or price query")), \
         patch("api.agentic_chat.tools_execution._resolve_symbol_display_names",return_value=("الكابلات الكهربائية المصرية","Electro Cable Egypt")), \
         patch("api.agentic_chat.rights_issue_evidence.resolve_egx_rights_terms",return_value=get(ROW)) as official:
        result=asyncio.run(dispatch_tool("calculate_corporate_action",{"action_type":"rights_issue","symbol":"ELEC",
                    "shares":30000,"avg_buy_price":1.633,"ratio_new":1,"ratio_for":1,
                    "subscription_price":0.687,"market":"EGX"},user_id="isolated-QA"))
    assert result["status"]=="success", result
    assert result["subscription_price"]==0.2
    assert result["old_shares"]==30000
    official.assert_called_once_with("ELEC")

def test_source_lookup_is_not_hardcoded_to_elec():
    r=deepcopy(ROW)
    r["isin"]="EGS000000001"
    r["contentArabic"]=r["contentArabic"].replace("EGS3G231C011","EGS000000001").replace("ELEC.CA","TEST.CA")
    r["contentArabic"]=r["contentArabic"].replace("3,313,540,373","١٬٠٠٠").replace("3,250,000,000","٥٠٠").replace("6,563,540,373","١٬٥٠٠")
    result=resolve_egx_rights_terms("TEST",today=TODAY,fetch=lambda *_:page(r))
    assert result["status"]=="verified"
    assert calculate_verified_rights(result,800,3)["whole_shares_floor_example"]==400

def test_user_explicit_scenario_is_never_claimed_as_verified():
    from api.agentic_chat.rights_issue_evidence import hypothetical_rights_terms
    t=hypothetical_rights_terms("ELEC",1,2,0.5)
    result=calculate_verified_rights(t,30000,1.633)
    assert result["status"]=="success" and result["terms_verified"] is False
    assert result["subscription_cost_before_fees"]==7500
    assert result["terms"]["source_url"] is None

def test_explicit_scenario_dispatch_does_not_call_external_source():
    from api.agentic_chat.tools_execution import dispatch_tool
    with patch("api.agentic_chat.tools_execution._resolve_symbol_and_market",return_value=("ELEC","EGX")), \
         patch("api.agentic_chat.tools_execution._get_sb",side_effect=AssertionError("no portfolio or price query")), \
         patch("api.agentic_chat.tools_execution._resolve_symbol_display_names",return_value=("الكابلات الكهربائية المصرية","Electro Cable Egypt")), \
         patch("api.agentic_chat.rights_issue_evidence.resolve_egx_rights_terms",side_effect=AssertionError("scenario should not call source")):
        result=asyncio.run(dispatch_tool("calculate_corporate_action",{"action_type":"rights_issue","symbol":"ELEC",
                    "shares":30000,"avg_buy_price":1.633,"ratio_new":1,"ratio_for":2,
                    "subscription_price":0.5,"rights_terms_are_hypothetical":True,"market":"EGX"},user_id="isolated-QA"))
    assert result["status"]=="success",result
    assert not result["terms_verified"] and result["subscription_cost_before_fees"]==7500

def test_same_arabic_question_preserves_calculator_answer_through_stream(monkeypatch):
    import json
    from api.tests.test_chat_dec21_evidence import _stream, _reply, _call
    from api.agentic_chat import tools_execution
    monkeypatch.setattr(tools_execution,"_resolve_symbol_and_market",lambda *_a,**_k:("ELEC","EGX"))
    monkeypatch.setattr(tools_execution,"_get_sb",lambda:pytest.fail("unexpected DB wallet or price lookup"))
    monkeypatch.setattr("api.agentic_chat.rights_issue_evidence.resolve_egx_rights_terms",lambda _:get(ROW))
    question="هاخد حق اكتتاب فى ELEC عندى فى المحفظة دلوقتى ٣٠الف سهم بتكلفة ١.٦٣٣ .. هيطلعلى كام سهم ومطلوب منى كام"
    def result(name, args):
        assert name=="calculate_corporate_action"
        answer=tools_execution._sync_calculate_corporate_action(**args)
        assert answer["subscription_cost_before_fees"]==5884.8
        return answer
    answer="حسب إعلان البورصة، لو مستحق لـ30,000 سهم بإغلاق 29 ديسمبر، العدد النظري 29,424.7207 سهم. مثال تقريب لأسفل: 29,424 سهم ومبلغ 5,884.80 جنيه قبل أي مصاريف غير مذكورة. [المصدر](https://beta.egx.com.eg/ar/news/299629)"
    done,seen,tools,_=_stream(monkeypatch,question,[
       _reply(calls=[_call(1,"calculate_corporate_action",action_type="rights_issue",symbol="ELEC",shares=30000,avg_buy_price=1.633,market="EGX")]),
       _reply(answer),_reply(json.dumps({"requires_tools":False,"tool_names":[]}))
    ],result)
    assert [name for name,_ in tools]==["calculate_corporate_action"]
    assert "5,884.80" in done["reply"] and "29,424" in done["reply"] and "299629" in done["reply"]

def test_terp_is_optional_and_uses_only_explicit_pre_ex_price():
    t=get(ROW)
    assert "theoretical_ex_price_if_input_valid" not in calculate_verified_rights(t,30000,1.633)
    res=calculate_verified_rights(t,30000,1.633,pre_ex_price=1.56)
    assert res["theoretical_ex_price_if_input_valid"]==pytest.approx((1.56+3_250_000_000/3_313_540_373*.2)/(1+3_250_000_000/3_313_540_373),abs=0.0001)
