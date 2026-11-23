from deadpan.main import check_azure


def test_with_no_endpoint_it_says_so_rather_than_describing_a_host(capsys):
    check_azure()
    printed = capsys.readouterr().out
    assert "No endpoint is set" in printed
    assert "host ending" not in printed
    assert "AZURE_OPENAI_ENDPOINT" in printed


def test_with_an_endpoint_it_names_the_domain_but_not_the_resource(monkeypatch, capsys):
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://my-resource.openai.azure.com")
    check_azure()
    printed = capsys.readouterr().out
    assert "a host ending .openai.azure.com" in printed
    assert "my-resource" not in printed
