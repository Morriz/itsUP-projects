"""Hand the private data mount to the application before reading any inputs."""
import os

os.umask(0o077)
# Restore copies the tree as root. Traverse only root-owned directories,
# handing them over last. An ordinary restart needs no privileged traversal.
def handover(path):
    info = os.lstat(path)
    if info.st_uid == 65532:
        return
    if info.st_uid != 0 or os.path.islink(path):
        raise SystemExit("unexpected state owner or link")
    if os.path.isdir(path):
        for entry in os.scandir(path):
            handover(entry.path)
    elif not os.path.isfile(path) or info.st_nlink != 1:
        raise SystemExit("unexpected state file")
    os.chown(path, 65532, 65532, follow_symlinks=False)


handover("/data")
os.setgroups([])
os.setgid(65532)
os.setuid(65532)
os.chmod("/data", 0o700)
os.execv("/bin/sh", ["sh", "/release/start.sh"])
