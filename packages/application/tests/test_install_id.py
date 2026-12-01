"""The install's id, read from its metric namespace (application.install_names)."""

from application.install_names import InstallNames


def test_the_install_id_is_read_from_its_metric_namespace():
    assert InstallNames(metric_namespace="Knoria/apne2").install_id == "apne2"
    assert InstallNames(metric_namespace="Knoria").install_id == ""  # the legacy install
    assert InstallNames(metric_namespace="Other/apne2").install_id == ""
