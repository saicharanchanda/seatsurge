// The session cookie is `Secure`, which browsers accept over plain HTTP only on localhost. Inside the
// Playwright container the stack is at traefik:8080, so forward localhost:8080 to traefik:8080.
import net from "node:net";

const [host, port] = (process.env.E2E_UPSTREAM ?? "traefik:8080").split(":");

net
  .createServer((client) => {
    const upstream = net.connect(Number(port), host);
    client.pipe(upstream).pipe(client);
    const close = () => {
      client.end();
      upstream.end();
    };
    client.on("error", close);
    upstream.on("error", close);
  })
  .listen(8080, "127.0.0.1", () => console.log(`forwarding localhost:8080 -> ${host}:${port}`));
