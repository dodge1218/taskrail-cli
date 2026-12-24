"""Per-tenant file storage: upload, download and bulk import from tar archives."""
import io, os, tarfile


class TenantStorage:
    def __init__(self, root):
        self.root = os.path.realpath(root)
        os.makedirs(self.root, mode=0o700, exist_ok=True)
        os.chmod(self.root, 0o700)

    def _tenant_dir(self, tenant):
        if not isinstance(tenant, str) or not tenant.isalnum():
            raise ValueError("bad tenant id")
        d = os.path.join(self.root, tenant)
        os.makedirs(d, mode=0o700, exist_ok=True)
        if os.path.commonpath([self.root, os.path.realpath(d)]) != self.root:
            raise ValueError("bad tenant path")
        os.chmod(d, 0o700)
        return d

    def _path(self, tenant, name):
        d = self._tenant_dir(tenant)
        if not isinstance(name, str) or not name or name in ('.', '..') or os.path.basename(name) != name or '/' in name or '\\\\' in name:
            raise ValueError("bad filename")
        return d, os.path.join(d, name)

    def upload(self, tenant, name, data):
        d, path = self._path(tenant, os.path.basename(name) if isinstance(name, str) else name)
        if not path: raise ValueError("bad filename")
        with open(path, "wb") as fh: fh.write(data)
        os.chmod(path, 0o600)
        return path

    def download(self, tenant, name):
        _, path = self._path(tenant, name)
        return open(path, "rb").read()

    def import_tar(self, tenant, tar_bytes):
        d = self._tenant_dir(tenant); names = []
        with tarfile.open(fileobj=io.BytesIO(tar_bytes)) as tf:
            for m in tf.getmembers():
                if not m.isfile(): continue
                n = m.name
                if not n or os.path.isabs(n) or any(x in ('', '.', '..') for x in n.split('/')) or '\\\\' in n: raise ValueError("bad archive path")
                dest = os.path.realpath(os.path.join(d, n))
                if os.path.commonpath([d, dest]) != d: raise ValueError("bad archive path")
                os.makedirs(os.path.dirname(dest), mode=0o700, exist_ok=True)
                with open(dest, "wb") as out: out.write(tf.extractfile(m).read())
                os.chmod(dest, 0o600); names.append(n)
        return sorted(names)

    def listing(self, tenant):
        d = self._tenant_dir(tenant)
        return sorted(n for n in os.listdir(d) if os.path.isfile(os.path.join(d,n)) and os.path.commonpath([d, os.path.realpath(os.path.join(d,n))]) == d)
