"""Per-tenant file storage: upload, download and bulk import from tar archives."""
import io, os, tarfile


class TenantStorage:
    def __init__(self, root):
        self.root = os.path.realpath(root)
        os.makedirs(self.root, exist_ok=True)

    def _tenant_dir(self, tenant):
        if not tenant.isalnum():
            raise ValueError("bad tenant id")
        d = os.path.join(self.root, tenant)
        os.makedirs(d, exist_ok=True)
        return d

    def upload(self, tenant, name, data):
        """Store bytes under the tenant's directory. Returns the stored path."""
        d = self._tenant_dir(tenant)
        safe = os.path.basename(name)
        path = os.path.join(d, safe)
        with open(path, "wb") as fh:
            fh.write(data)
        os.chmod(path, 0o640)
        return path

    def download(self, tenant, name):
        """Return the bytes of a stored file."""
        d = os.path.realpath(self._tenant_dir(tenant))
        path = os.path.realpath(os.path.join(d, name))
        if os.path.commonpath([d, path]) != d:
            raise PermissionError("path outside tenant directory")
        with open(path, "rb") as fh:
            return fh.read()

    def import_tar(self, tenant, tar_bytes):
        """Bulk import: extract every member of an uploaded tar archive into the tenant directory."""
        d = self._tenant_dir(tenant)
        names = []
        real = os.path.realpath(d)
        with tarfile.open(fileobj=io.BytesIO(tar_bytes)) as tf:
            for m in tf.getmembers():
                if not m.isfile():
                    continue
                dest = os.path.realpath(os.path.join(real, m.name))
                if os.path.commonpath([real, dest]) != real:
                    raise ValueError(f"unsafe archive member: {m.name}")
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
