import roadwatch


def test_version_is_non_empty_string():
    assert isinstance(roadwatch.__version__, str)
    assert roadwatch.__version__
