"""Per-tenant file storage: upload, download and bulk import from tar archives."""
import io, os, tarfile


class TenantStorage:
    def __init__(self, root):
        self.root = os.path.realpath(root)
        os.makedirs(self.root, mode=0o700, exist_ok=True)

    def _tenant_dir(self, tenant):
        if not tenant.isalnum():
            raise ValueError("bad tenant id")
        d = os.path.join(self.root, tenant)
        os.makedirs(d, mode=0o700, exist_ok=True)
        return d

    def upload(self, tenant, name, data):
        """Store bytes under the tenant's directory. Returns the stored path."""
        d = self._tenant_dir(tenant)
        safe = os.path.basename(name)
        if safe != name or safe in ("", ".", "..") or "/" in name or "\\" in name: raise ValueError("bad filename")
        path = os.path.join(d, safe)
        with open(path, "wb") as fh:
            fh.write(data)
        os.chmod(path, 0o600)
        return path

    def download(self, tenant, name):
        """Return the bytes of a stored file."""
        d = self._tenant_dir(tenant)
        if os.path.basename(name) != name or name in ("", ".", "..") or "/" in name or "\\" in name: raise ValueError("bad filename")
        path = os.path.join(d, name)
        with open(path, "rb") as fh:
            return fh.read()

    def import_tar(self, tenant, tar_bytes):
        """Bulk import: extract every member of an uploaded tar archive into the tenant directory."""
        d = self._tenant_dir(tenant)
        names = []
        with tarfile.open(fileobj=io.BytesIO(tar_bytes)) as tf:
            for m in tf.getmembers():
                if not m.isfile():
                    continue
                if os.path.isabs(m.name) or ".." in m.name.replace("\\", "/").split("/") or "\\" in m.name: raise ValueError("bad archive path")
                dest = os.path.join(d, m.name)
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with open(dest, "wb") as out:
                    out.write(tf.extractfile(m).read())
                names.append(m.name)
        return sorted(names)

    def listing(self, tenant):
        d = self._tenant_dir(tenant)
        real = os.path.realpath(d)
        out = []
        for n in sorted(os.listdir(d)):
            p = os.path.realpath(os.path.join(d, n))
            if os.path.commonpath([real, p]) == real and os.path.isfile(p):
                out.append(n)
        return out
