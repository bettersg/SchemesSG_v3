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
        ("Get started", "Get the application form"),
        ("View page", "View the scheme page"),
        ("Find link", "Find the application link"),
        ("Read more", "Read https://example.test/apply"),
        ("Book appointment", "Book an appointment at a Social Service Office"),
        ("打开网站", "打开该计划的官方网站"),
        ("查看官网", "查看申请方法"),
        ("获取申请表", "获取该计划的申请表格"),
        ("网上申请", "网上申请该计划"),
        ("Buka laman web", "Buka laman web rasmi skim ini"),
        ("Dapatkan borang", "Dapatkan borang permohonan"),
        ("Mohon di sini", "Mohon skim ini"),
        ("இணையதளத்தைத் திறக்கவும்", "திட்டத்தின் இணையதளத்தைப் பார்வையிடவும்"),
        ("விண்ணப்பிக்கவும்", "ஆன்லைனில் விண்ணப்பிக்கவும்"),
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
