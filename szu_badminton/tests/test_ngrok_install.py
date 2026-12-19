import io,zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
import pytest


def test_official_archive_extraction_never_extracts_extra_paths():
    from utils.install_ngrok import extract_agent
    stream=io.BytesIO()
    with zipfile.ZipFile(stream,'w') as archive:
        archive.writestr('ngrok.exe',b'unsigned fixture; do not run')
        archive.writestr('../unexpected.txt',b'must not extract')
    with TemporaryDirectory(dir=Path(__file__).parent) as folder:
        target=extract_agent(stream.getvalue(),Path(folder))
        assert target.name=='ngrok.exe'
        assert list(Path(folder).iterdir())==[target]
        with pytest.raises(ValueError):extract_agent(b'invalid zip',Path(folder))
