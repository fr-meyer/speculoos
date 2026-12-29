"""Fixed, read-only program for the Gateway's exported Node client.

Send this module over stdin. No files are installed in the Gateway, and
card/boot arguments are never evaluated as JavaScript. The SDK manages its
own local identity. No credentials cross this interface.
"""

SDK_READ = r"""
const [cardId, expectedBoot] = process.argv.slice(2);
const namespaceMethod = "gateway.workerNamespace.get";
const runsMethod = "workboard.cards.runs";
const bounded = x => typeof x === "string" && x.length > 0 && x.length <= 96 &&
    x.trim() === x && !/[\x00-\x1f\x7f-\x9f]/.test(x);
const allowed = ["token", "password", "device-token", "tailscale", "trusted-proxy"];
const failure = {blocked: "gateway_sdk_transport_unavailable"};

async function read(GatewayClient) {
    let client, helloCount = 0, settled = false, resolve;
    const result = new Promise(done => { resolve = done; });
    const finish = value => {
        if (settled) return;
        settled = true;
        resolve(value);
    };
    const fail = () => finish(failure);
    const current = () => !settled && helloCount === 1 && client.connected === true;
    async function onHello(hello) {
        ++helloCount;
        const {bootId, connId} = hello?.server ?? {};
        const {method, role, scopes} = hello?.auth ?? {};
        const methods = hello?.features?.methods;
        if (!current() || !Number.isSafeInteger(hello?.protocol) || hello.protocol < 1 ||
            !bounded(bootId) || !bounded(connId) || (expectedBoot && expectedBoot !== bootId) ||
            !allowed.includes(method) || role !== "operator" ||
            !Array.isArray(scopes) || scopes.length !== 1 || scopes[0] !== "operator.read") {
            return finish({blocked: "gateway_sdk_proof_required"});
        }
        if (!Array.isArray(methods) || !methods.includes(namespaceMethod) || !methods.includes(runsMethod)) {
            return finish({blocked: "verified_workboard_runs_unavailable"});
        }
        // The client connects directly to one fixed loopback URL. Check the
        // authenticated hello before sending either request on this socket.
        const connection = {
            protocol: hello.protocol, server: {bootId, connId},
            auth: {method, role, scopes: [...scopes]}, endpointMatch: true, bootMatch: true
        };
        const proof = (method, result) => ({kind: "gateway-verified-read", method, connection, result});
        const ns = await client.request(namespaceMethod, {}, {timeoutMs: 10000});
        if (!current() || ns?.bootId !== bootId || !bounded(ns?.namespace)) return fail();
        let runs;
        try {
            runs = await client.request(runsMethod, {id: cardId}, {timeoutMs: 10000});
        } catch (error) {
            if (current() && /\bdatabase(?: table)? is locked\b/i.test(error?.message ?? "")) {
                return finish({blocked: "workboard_database_locked"});
            }
            return fail();
        }
        if (!current() || runs?.card?.id !== cardId || !Array.isArray(runs?.attempts) ||
            runs.attempts.length > 200 ||
            !runs.attempts.every(x => x && typeof x === "object" && !Array.isArray(x))) return fail();
        finish({namespace: proof(namespaceMethod, ns), runs: proof(runsMethod, runs)});
    }
    client = new GatewayClient({
        url: "ws://127.0.0.1:18789", clientName: "cli", mode: "cli",
        role: "operator", scopes: ["operator.read"], sharedStateMode: "read-only",
        onHelloOk: hello => { onHello(hello).catch(fail); },
        onClose: fail, onConnectError: fail
    });
    const timer = setTimeout(fail, 26000);
    try {
        client.start();
        return await result;
    } finally {
        clearTimeout(timer);
        await client.stopAndWait({timeoutMs: 2000});
    }
}

let output;
try {
    const {GatewayClient} = await import("openclaw/plugin-sdk/gateway-runtime");
    output = JSON.stringify(await read(GatewayClient));
} catch {
    output = JSON.stringify(failure);
}
process.stdout.write(Buffer.byteLength(output) <= 2000000 ? output : JSON.stringify(failure));
"""
