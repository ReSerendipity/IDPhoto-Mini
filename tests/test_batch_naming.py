"""批量 ZIP 命名规则（IDP-07）：默认名、模板占位符、路径/非法字符清洗。"""

from __future__ import annotations

import time

import pytest

from idphoto.service import batch_zip_filename


def test_default_name_uses_count():
    assert batch_zip_filename(3) == "idphoto_batch_3.zip"


def test_template_supports_count_job_id_and_date():
    today = time.strftime("%Y%m%d")
    name = batch_zip_filename(2, "job123", template="证件照_{date}_{job_id}_{count}.zip")
    assert name == f"证件照_{today}_job123_2.zip"


@pytest.mark.parametrize(
    "template",
    ["../../evil.zip", "/tmp/evil.zip", "..\\..\\evil.zip"],
)
def test_template_cannot_escape_directory(template):
    name = batch_zip_filename(2, template=template)
    assert "/" not in name and "\\" not in name
    assert name.endswith(".zip")


def test_invalid_placeholder_falls_back_to_default():
    assert batch_zip_filename(2, template="{unknown}.zip") == "idphoto_batch_2.zip"


def test_bad_characters_are_replaced_and_suffix_added():
    assert batch_zip_filename(2, template='a:b*c?.zip') == "a_b_c_.zip"
    assert batch_zip_filename(2, template="bundle") == "bundle.zip"


def test_empty_template_falls_back_to_default():
    assert batch_zip_filename(2, template="   ") == "idphoto_batch_2.zip"
