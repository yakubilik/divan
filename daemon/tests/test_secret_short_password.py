from divan import secrets


def test_short_password_said_with_the_word_is_found():
    assert [h.kind for h in secrets.find("password=asd1")] == ["password"]


def test_short_plain_word_after_password_is_not_a_secret():
    assert secrets.find("password: none") == []
