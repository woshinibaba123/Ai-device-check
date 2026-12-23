"""Package only portable cloud service sources; never include local data or tokens."""
from pathlib import Path
import tarfile
ROOT=Path(__file__).resolve().parents[1]

def package(destination=None):
    target=Path(destination or ROOT/'outputs/cloud-library/devicecheck-cloud-library.tar.gz');target.parent.mkdir(parents=True,exist_ok=True)
    files={name:ROOT/name for name in ('cloud_server.py','devicecheck/__init__.py','devicecheck/cloud/__init__.py','devicecheck/cloud/cloud_protocol.py','devicecheck/cloud/cloud_memory_protocol.py','devicecheck/cloud/module_scripts.py')}
    for name in ('Dockerfile','compose.yaml','.env.example','README.md'):files[name]=ROOT/'deploy/cloud-library'/name
    with tarfile.open(target,'w:gz') as archive:
        for name,path in files.items():archive.add(path,arcname='devicecheck-cloud-library/'+name,recursive=False)
    return target

if __name__=='__main__':print(package())
