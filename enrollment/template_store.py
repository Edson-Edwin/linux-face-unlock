"""Write user-scoped TPM credentials without putting the plaintext in a temporary file."""
import base64
import ctypes
import fcntl
import hmac
import os
import resource
import stat
import subprocess
import tempfile
from pathlib import Path

MAGIC = b'FACELOCK-TPM2-V1\n'
MAX_MODEL_BYTES = 5 * 1024 * 1024
CREDS = '/usr/bin/systemd-creds'
# sd_id128 modes defined in systemd's src/shared/creds-util.h (scoped host + TPM,
# optionally with a signed PCR policy). A host-only/null credential must fail closed.
TPM_MODES = {bytes.fromhex('ef4ac13679a9480ea7db68897f9f165d'),
             bytes.fromhex('adbc4ca3efb64201ba881b6f2e4095ea')}


def is_tpm_credential(data):
    try:
        return base64.b64decode(data[:24], validate=True)[:16] in TPM_MODES
    except ValueError:
        return False


def disable_dumping():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if ctypes.CDLL(None).prctl(4, 0, 0, 0, 0):
        raise RuntimeError('Unable to disable process dumping.')


def credential(action, data, uid):
    command = [CREDS, '--no-ask-password', f'--uid={uid}', '--name=facelock-template']
    if action == 'encrypt':
        # Never auto-select a weaker key on a machine without a usable TPM.
        command += ['--with-key=host+tpm2', '--tpm2-pcrs=7']
    command.extend([action, '-', '-'])
    try:
        return subprocess.run(command, input=data, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, timeout=12, check=True,
                              env={'LANG': 'C'}).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError('TPM credential operation failed. Check systemd-creds 256+, TPM2 and PCR 7 state.') from exc


def seal(data, uid):
    encrypted = credential('encrypt', data, uid)
    if not is_tpm_credential(encrypted) or len(encrypted) + len(MAGIC) > MAX_MODEL_BYTES:
        raise ValueError('Unsupported TPM credential format or size.')
    if not hmac.compare_digest(credential('decrypt', encrypted, uid), data):
        raise ValueError('Encrypted enrollment did not verify.')
    return MAGIC + encrypted


def write_record(dest, data, uid, replace=False):
    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as staged:
        staged_path = Path(staged.name)
        try:
            staged.write(data)
            staged.flush()
            subprocess.run(['/usr/bin/setfacl', '-m', f'u:{uid}:r--', staged.name], check=True)
            os.fsync(staged.fileno())
            if replace:
                os.replace(staged_path, dest)
            else:
                os.link(staged_path, dest)
        finally:
            staged_path.unlink(missing_ok=True)
    directory = os.open(dest.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def protect_existing(dest, uid):
    fd = os.open(dest, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as source:
        fcntl.flock(source.fileno(), fcntl.LOCK_EX)
        info = os.fstat(source.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022
                or info.st_nlink != 1 or not 0 < info.st_size <= MAX_MODEL_BYTES):
            raise ValueError('Expected a private administrator-controlled enrollment.')
        if not os.path.samestat(info, dest.lstat()):
            raise ValueError('Enrollment changed concurrently. Retry.')
        data = source.read(MAX_MODEL_BYTES + 1)
        if data.startswith(MAGIC):
            if not is_tpm_credential(data[len(MAGIC):]):
                raise ValueError('Unsupported TPM credential format.')
            credential('decrypt', data[len(MAGIC):], uid)
            return False
        if not data.lstrip().startswith(b'[') or len(data) != info.st_size:
            raise ValueError('Unexpected enrollment format.')
        encrypted = seal(data, uid)
        write_record(dest, encrypted, uid, replace=True)
        return True
