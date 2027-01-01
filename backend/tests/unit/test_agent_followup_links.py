"""A suggestion only fills the message box, so none may promise a website or form (#565)."""

import json

import pytest

from agent.followup import sanitize_followup_content


@pytest.mark.parametrize(
    ("label", "value"),
    [
        # Said by the chat on staging.
        ("Open website", "Visit the North West Utilities Assistance Scheme website"),
        ("Open scheme website", "Open the North West Utilities Assistance Scheme website"),
        ("Check website", "Check the official website for updates"),
        ("Apply here", "Apply for the scheme"),
        ("Apply online", "Apply online for the scheme"),
        ("Apply for ComCare", "Apply for ComCare online"),
        ("Start application", "Start my application online"),
        ("Check portal", "Check the application portal"),
        ("Make appointment", "Make an appointment at a Social Service Office"),
        ("Start application", "Start the online application"),
        ("Go online", "Go online to apply"),
        ("Scheme site", "Launch the scheme site"),
        ("Use e-service", "Access the e-service"),
        ("Web address", "Share the web address for this scheme"),
        ("Get started", "Get the application form"),
        ("View page", "View the scheme page"),
        ("Find link", "Find the application link"),
        ("Read more", "Read https://example.test/apply"),
        ("Book appointment", "Book an appointment at a Social Service Office"),
        ("Contact office", "Contact a Social Service Office to book an appointment"),
        ("打开网站", "打开该计划的官方网站"),
        ("查看官网", "查看申请方法"),
        ("获取申请表", "获取该计划的申请表格"),
        ("网上申请", "网上申请该计划"),
        ("申请计划", "线上申请该计划"),
        ("提交申请", "在网上提交申请"),
        ("申请", "点击这里申请"),
        ("上网申请", "上网申请这个计划"),
        ("填表", "帮我填表"),
        ("官方站点", "查看官方站点"),
        ("網上申請", "網上申請該計劃"),
        ("下載表格", "下載申請表格"),
        ("预约咨询", "联系托儿中心预约补贴咨询"),
        ("联系幼儿园", "联系孩子就读的幼儿园，预约协助办理补贴申请"),
        ("聯絡中心", "聯絡中心預約並了解補貼"),
        ("Buka laman web", "Buka laman web rasmi skim ini"),
        ("Dapatkan borang", "Dapatkan borang permohonan"),
        ("Mohon di sini", "Mohon skim ini"),
        ("Mohon bantuan", "Mohon bantuan ini secara dalam talian"),
        ("Buat permohonan", "Buat permohonan dalam talian"),
        ("Alamat web", "Kongsi alamat web skim ini"),
        ("Portal agensi", "Pergi ke portal agensi"),
        ("Buat temu janji", "Buat temu janji di Pejabat Khidmat Sosial"),
        ("Hubungi SSO", "Hubungi SSO untuk membuat temu janji"),
        ("இணையதளத்தைத் திறக்கவும்", "திட்டத்தின் இணையதளத்தைப் பார்வையிடவும்"),
        ("விண்ணப்பிக்கவும்", "ஆன்லைனில் விண்ணப்பிக்கவும்"),
        ("விண்ணப்பிக்கவும்", "இணையம் வழியாக விண்ணப்பிக்கவும்"),
        ("தளத்தைத் திறக்கவும்", "அதிகாரப்பூர்வ தளத்தைத் திறக்கவும்"),
        ("இணைய முகவரி", "இணைய முகவரியைத் தாருங்கள்"),
        ("படிவத்தைப் பெறுக", "விண்ணப்பப் படிவத்தைப் பெறவும்"),
    ],
)
def test_drops_only_the_suggestion_that_promises_a_website_or_form(label, value):
    content = json.dumps({label: value, "Check eligibility": "Check whether I qualify"})

    assert json.loads(sanitize_followup_content(content)) == {"Check eligibility": "Check whether I qualify"}


@pytest.mark.parametrize(
    ("label", "value"),
    [
        ("Find online courses", "Find online courses that are open to seniors"),
        ("Find other help", "Find other forms of financial help"),
        ("Open to seniors", "Find schemes that are open to seniors"),
        ("Visit requirements", "Check whether a home visit is needed"),
        ("Submit late", "Check what happens if I submit documents late"),
        ("Book subsidies", "Find help to pay for school books"),
        ("Check appointments", "Check whether I can book an appointment with ECDA"),
        ("Cara temu janji", "Semak cara membuat temu janji di SSO"),
        ("预约要求", "查看是否需要先预约"),
        ("确认预约", "联系 ECDA 确认是否可以预约"),
        ("了解申请", "了解线上申请所需的 Singpass 和办理步骤"),
        ("了解申请方式", "查找可以在线申请的托儿费援助及其申请方式"),
        ("比较申请方式", "比较线上申请与社署服务中心申请方式"),
        ("Check ComLink+", "Check whether my family qualifies for ComLink+"),
        ("Check information", "Find information on the platform fee"),
        ("Find application steps", "Find the application steps and required documents"),
        ("比较计划", "用表格比较这两个计划"),
        ("准备文件", "查看申请时需要提交哪些文件"),
        ("查看资格", "查看我是否符合申请资格"),
        ("Cari pengalaman kerja", "Cari skim pengalaman kerja untuk saya"),
        ("திறன் பயிற்சி", "திறன் பயிற்சித் திட்டங்களைக் கண்டறியவும்"),
    ],
)
def test_keeps_suggestions_the_chat_can_answer(label, value):
    content = json.dumps({label: value})

    assert json.loads(sanitize_followup_content(content)) == {label: value}


def test_a_turn_with_nothing_left_has_no_suggestions():
    assert sanitize_followup_content('{"Open website": "Visit the website"}') == "{}"
