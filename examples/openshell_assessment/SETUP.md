# OpenShell and OpenClaw, without root

One Linux machine (x86_64, a kernel with Landlock), Docker, Node 24, Python 3.10+. Nothing here touches an OpenClaw you already use: this one gets its
own folder, configuration and gateway. Used and tested here: OpenShell 0.1.12, OpenClaw 2026.12.16.

## OpenShell

Download from the v0.1.12 release of the OpenShell repository, check each file against the release's checksums, and unpack: `openshell` (musl) and
`openshell-gateway` side by side, and `openshell-driver-docker`, `openshell-supervisor`, `openshell-sandbox` in `libexec/openshell/` next to them.
(v0.1.13 no longer has the Docker driver.) Docker sandboxes need keys and mutual TLS:

    openshell-gateway generate-certs --output-dir ./tls
    # gateway.toml
    [openshell]
    version = 2
    [openshell.gateway]
    guest_tls_ca = "<abs>/tls/ca.crt"
    [openshell.gateway.gateway_jwt]
    signing_key_path = "<abs>/tls/jwt/signing.pem"
    public_key_path  = "<abs>/tls/jwt/public.pem"
    kid_path         = "<abs>/tls/jwt/kid"
    gateway_id = "openshell"

    # environment: XDG_CONFIG_HOME, XDG_DATA_HOME, XDG_STATE_HOME in a private folder, OPENSHELL_COMPUTE_DRIVER=docker, OPENSHELL_TLS_CERT=tls/server/tls.crt,
    # OPENSHELL_TLS_KEY=tls/server/tls.key, OPENSHELL_TLS_CLIENT_CA=tls/ca.crt, OPENSHELL_ENABLE_MTLS_AUTH=true
    openshell-gateway --config gateway.toml --port 17670 &
    openshell gateway add https://127.0.0.1:17670 --local --name openshell
    openshell status        # Connected, Authenticated (mTLS transport)

The XDG variables must also be set where OpenClaw's gateway and TaskRail run, or OpenShell answers "Unknown gateway".

## OpenClaw

    npm install --prefix ~/tr-oc openclaw@2026.12.16
    export PATH=~/tr-oc/node_modules/.bin:$PATH OPENCLAW_STATE_DIR=~/tr-oc/state OPENCLAW_HOME=~/tr-oc/home     # chmod 700 both
    openclaw plugins install @openclaw/openshell-sandbox      # goes to ~/tr-oc/state/extensions/openshell

Then your model provider, in the way OpenClaw's own guide says. OpenClaw refuses a policy file that lies below a folder other users can write to. (`/tmp` itself is fine: there, users cannot
replace the files of others.) OpenClaw warns if your Node lacks
the December 2026 security fixes; then update Node.
