# Docker networking lab (run these and explain every output)
1. `docker network create --driver bridge --subnet 172.30.0.0/24 shopnet`
2. `docker run -d --name redis --network shopnet redis:7.4-alpine`
3. `docker run --rm --network shopnet alpine sh -c "apk add -q bind-tools curl; dig +short redis; nc -zv redis 6379"`
4. Same command on the default `bridge` network: why does `redis` not resolve? (embedded DNS 127.0.0.11 only on user-defined networks)
5. `docker network inspect shopnet` -> find the container IPs and gateway.
6. Start the full stack (docker-compose.yml). Prove that `frontend` can reach `order-service` but
   the `backend` network is `internal: true`: `docker compose exec order-service wget -qO- https://example.com` must fail.
7. `--network host` vs `-p 8080:8080`: compare `ss -tulpn` on the host.
8. `docker run --network none alpine ip a` -> only loopback.
9. Publish to localhost only: `-p 127.0.0.1:5432:5432` and verify from another machine that it is closed.
10. Macvlan/ipvlan (Linux only): give a container an IP on your LAN.
