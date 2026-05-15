from fastapi import Request


async def real_ip_middleware(request: Request, call_next):
    x_forwarded_for = request.headers.get("x-forwarded-for")
    x_real_ip = request.headers.get("x-real-ip")
    real_ip = ""

    if x_forwarded_for:
        real_ip = x_forwarded_for.split(",")[0].strip()
    elif x_real_ip:
        real_ip = x_real_ip.strip()

    if real_ip and request.scope.get("client"):
        new_scope = request.scope.copy()
        new_scope["client"] = (real_ip, request.scope["client"][1])
        request._scope = new_scope

    return await call_next(request)
