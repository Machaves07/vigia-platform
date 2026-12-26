"""Declaración obligatoria de cada ruta (BR-NUC-91, BR-NUC-15; PR-NUC-37; PAT-NUC-SEG-06).

Denegación por defecto: toda ruta declara **exactamente una** de estas cuatro cosas, como
dependencia de FastAPI:

- ``requires(clave)``: la clave de permiso que exige (``users.manage``…), que debe existir en la
  matriz de permisos que recibe la fábrica (TASK-125 la aporta desde ``identity.authz``);
- ``authenticated(SessionRoute.X)``: la ruta solo exige una **sesión utilizable**, sin clave de la
  matriz (``business-logic-model.md`` §10.2, «sesión»: ``GET /me``, las sesiones propias, el cambio
  de contraseña y la aceptación del aviso). Es otra **lista cerrada** (``SessionRoute``): lo que
  hace cada una solo afecta a la persona de la sesión. La cadena valida la sesión igual que en una
  ruta con permiso; sin sesión válida, ``unauthenticated``;
- ``unauthenticated(UnauthenticatedRoute.X)``: la ruta está en la **lista cerrada**
  ``UnauthenticatedRoute`` (inicio de sesión, segundo factor y su inscripción con la sesión
  pendiente, cierre de sesión, aceptación de invitación, salud superficial, claves públicas de
  ``checkpoint`` y hash del verificador, la salud profunda, que es interna, los estáticos de la
  aplicación de página única: pantallas, ``/assets/*``, ``/version.json`` y ``/robots.txt``, y el
  relevo firmado del almacén, que solo existe en integración, TASK-607);
  método y plantilla de la ruta deben coincidir con los de la lista;
- ``node_route(NodeRoute.X)`` (A-51): la ruta es una de las **rutas del contrato** de U-01
  (las diez obligatorias y, desde v1.5.0, la foto del episodio de A-112) bajo ``/api/nodes``
  (``NodeRoute``, lista cerrada; el descubrimiento de versión ``GET conformance-profile`` no se
  implementa en v1). Sin sesión ni clave de la matriz:
  la identifica el certificado del nodo. Toda ruta bajo ``/api/nodes`` debe declarar
  ``node_route`` y ninguna otra puede hacerlo; método y plantilla deben coincidir con su entrada.
  Su límite de cuerpo es el de su entrada (``NodeRoute.max_body_bytes``), así que no declara
  ``body_limit``.

``check_routes`` recorre las rutas de la aplicación al construirla y devuelve un problema en
español por cada ruta sin declaración, con dos declaraciones, con una clave inexistente, que no
coincide con su entrada de la lista, o que no es una ruta de FastAPI (un ``Mount`` o una ruta de
Starlette sin declarar). La fábrica no arranca si hay alguno. Cada declaración puede enumerar los
``detail_code`` que la ruta responde; todos deben estar registrados.

En la petición, ``requires`` delega en el ``Authorizer`` de la aplicación (cadena de middleware,
TASK-134, y ``identity.authz.authorize``, TASK-125). Sin autorizador instalado **deniega** con
``unauthenticated``: nunca deja pasar. ``node_route`` delega igual en la ``NodeGate`` de la
aplicación (``node_api``, TASK-206: freno, tasa, versión, certificado y alcance, tamaño y
esquema); sin ella deniega con ``internal_error``, que la clase ``node`` responde como
``temporarily_unavailable``.

La declaración es el último eslabón de la cadena fija (``request_state.ChainStep.AUTHORIZATION``):
antes de autorizar, toda ruta (también las públicas) exige que la petición haya pasado por los
diez eslabones anteriores en su orden y que la ruta que resolvió la cadena sea esta. Si no,
``internal_error``: una cadena desordenada, incompleta o que resolvió otra ruta nunca deja pasar.

``body_limit(n)`` (opcional, una por ruta de personas) declara un límite de cuerpo propio en
bytes; sin ella rige el de 1 MB de la cadena. Las rutas del contrato no la usan: su límite es el de
su ``NodeRoute`` (BR-CTR-12, BR-GOB-86).

``APP_SCREEN`` (``/{screen_path:path}``) solo se admite en una ruta que coincide únicamente con
navegaciones a pantallas (``navigation_only``: la ruta de ``shared.api.static``, reconocida por su
clase exacta y no por un atributo que otra unidad podría copiar): en cualquier otra sería un
comodín público delante de la API.
"""

from __future__ import annotations

import enum
import re
from collections.abc import Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, Protocol

from fastapi import Depends, Request
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, iter_route_contexts
from starlette.routing import BaseRoute

from vigia_platform.shared.api.errors import ApiError, ApiErrorCode, DetailCodeRegistry
from vigia_platform.shared.api.request_state import MIDDLEWARE_CHAIN, request_state
from vigia_platform.shared.observability.logging import get_logger

__all__ = [
    "MAX_ROUTE_BODY_LIMIT_BYTES",
    "NODE_GATE_STATE_KEY",
    "NODE_PREFIX",
    "PERMISSION_KEY",
    "Authorizer",
    "DeclaredRoute",
    "DenyAll",
    "Exposure",
    "NodeGate",
    "NodeRoute",
    "RouteDeclaration",
    "SessionRoute",
    "UnauthenticatedRoute",
    "authenticated",
    "body_limit",
    "check_routes",
    "is_node_path",
    "iter_declared_routes",
    "node_route",
    "requires",
    "unauthenticated",
]

PERMISSION_KEY: Final = re.compile(r"[a-z][a-z_]{0,31}(?:\.[a-z][a-z_]{0,31}){1,3}")
"""Forma de una clave de permiso (``ledger.read``, ``platform.keys.rotate``)."""
MAX_ROUTE_BODY_LIMIT_BYTES: Final = 20 * 1024 * 1024
"""Tope de un límite de cuerpo propio (``body_limit``) ``[objetivo propio]``: el de un documento de
planta (``DOCUMENTS_MAX_BYTES``), que solo entra por el relevo del almacén (``local`` e
``integration``). Ninguna otra ruta se acerca: cada una declara el suyo o usa el de la cadena."""
NODE_PREFIX: Final = "/api/nodes"
"""Prefijo de las rutas del contrato (``ingest_base_url``, ``domain-entities.md`` §4 de U-01)."""
NODE_GATE_STATE_KEY: Final = "vigia_node_gate"

_log = get_logger("shared.api.declarations")

_DOCS_PATHS: Final = frozenset({"/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"})
"""Rutas de documentación que FastAPI añade por su cuenta; solo existen fuera de producción."""


class Exposure(enum.StrEnum):
    PUBLIC = "public"
    """Detrás del balanceador público, sin sesión."""
    INTERNAL = "internal"
    """Sin sesión, pero el balanceador no la publica (salud profunda, BR-NUC-97)."""


class UnauthenticatedRoute(enum.Enum):
    """Lista pública cerrada (BR-NUC-91): método, plantilla y exposición.

    Añadir una entrada es un cambio revisado del código; las rutas del contrato para nodos
    (autenticación mutua) las añade U-03 con su propio mecanismo.
    """

    AUTH_LOGIN = ("POST", "/auth/login", Exposure.PUBLIC)
    AUTH_SECOND_FACTOR = ("POST", "/auth/second-factor", Exposure.PUBLIC)
    # Solo con la sesión **pendiente** (BR-NUC-22): la ruta la valida para ese fin y nada más.
    AUTH_SECOND_FACTOR_ENROLL = ("POST", "/auth/second-factor/enroll", Exposure.PUBLIC)
    # Cierra la sesión de la cookie aunque ya haya vencido o falte el aviso (BR-NUC-27).
    AUTH_LOGOUT = ("POST", "/auth/logout", Exposure.PUBLIC)
    INVITATION_ACCEPT = ("POST", "/invitations/{token}/accept", Exposure.PUBLIC)
    HEALTH_LIVE = ("GET", "/health/live", Exposure.PUBLIC)
    CHECKPOINT_KEYS = ("GET", "/.well-known/vigia-checkpoint-keys", Exposure.PUBLIC)
    VERIFIER_HASH = ("GET", "/.well-known/vigia-verifier", Exposure.PUBLIC)
    HEALTH_READY = ("GET", "/health/ready", Exposure.INTERNAL)
    # Aplicación de página única (pendiente nº 10 ampliado, D-3; ``shared.api.static``). La
    # pantalla solo responde a navegaciones y a las rutas de ``static.SCREEN_ROUTES``.
    APP_SCREEN = ("GET", "/{screen_path:path}", Exposure.PUBLIC)
    APP_ASSET = ("GET", "/assets/{asset_path:path}", Exposure.PUBLIC)
    APP_VERSION = ("GET", "/version.json", Exposure.PUBLIC)
    ROBOTS = ("GET", "/robots.txt", Exposure.PUBLIC)
    # Relevo firmado del almacén (TASK-607, A-130): **solo** en ``local`` e ``integration`` y solo
    # con ``VIGIA_STORE_RELAY=1`` (sin él la ruta no existe). La URL es la capacidad, como una de
    # S3: ni sesión ni auditoría propia; decide el token HMAC de la consulta (``store_relay``).
    STORE_RELAY_READ = ("GET", "/store-relay/object", Exposure.PUBLIC)
    STORE_RELAY_WRITE = ("PUT", "/store-relay/object", Exposure.PUBLIC)

    @property
    def method(self) -> str:
        return str(self.value[0])

    @property
    def path(self) -> str:
        return str(self.value[1])

    @property
    def exposure(self) -> Exposure:
        return Exposure(self.value[2])


class SessionRoute(enum.Enum):
    """Rutas que exigen una sesión utilizable y ninguna clave de la matriz (§10.2, «sesión»).

    Lista cerrada: cada una actúa solo sobre la persona de la sesión (sus datos, sus sesiones, su
    contraseña, su aceptación del aviso). Añadir una entrada es un cambio revisado del código.
    """

    ME = ("GET", "/me")
    AUTH_SESSIONS = ("GET", "/auth/sessions")
    AUTH_SESSIONS_CLOSE_OTHERS = ("POST", "/auth/sessions/close-others")
    AUTH_PASSWORD = ("POST", "/auth/password")
    PRIVACY_NOTICE_ACCEPT = ("POST", "/privacy-notice/accept")

    @property
    def method(self) -> str:
        return str(self.value[0])

    @property
    def path(self) -> str:
        return str(self.value[1])


class NodeRoute(enum.Enum):
    """Las once rutas del contrato (A-51; ``domain-entities.md`` §4 de U-01; A-112).

    Cada entrada: ``operation_id`` de ``ingest.yaml``, método, plantilla relativa a
    ``/api/nodes`` y límite del cuerpo **descomprimido** en bytes (BR-CTR-12 y la nota de
    NFR-GOB-33: 16 KB la rotación y sin cuerpo la confirmación y el catálogo; 524 288 la foto del
    episodio, A-112, 307 200 hasta el contrato 1.7.x). Añadir una entrada
    es un cambio revisado del código; ``tests/unit/test_node_route_declarations.py`` la compara con
    ``OPERATIONS`` del esqueleto de U-01.
    """

    ENROLLMENT = ("post_enrollment", "POST", "/enrollment", 16_384)
    CREDENTIAL_ROTATION = ("post_credential_rotation", "POST", "/credential-rotations", 16_384)
    # v1.7.0 (TASK-616): el latido lleva ``process_minutes`` y sube a 256 KB.
    HEARTBEAT = ("post_heartbeat", "POST", "/heartbeats", 262_144)
    FINDING = ("post_finding", "POST", "/findings", 262_144)
    DETECTION_REVIEW = ("post_detection_review", "POST", "/detection-reviews", 262_144)
    OBSERVABILITY_EVENT = ("post_observability_event", "POST", "/observability-events", 65_536)
    CLIP_UPLOAD = ("post_clip_upload", "POST", "/clip-uploads", 16_384)
    CLIP_CONFIRMATION = (
        "post_clip_upload_confirmation",
        "POST",
        "/clip-uploads/{clip_id}/confirmation",
        0,
    )
    ZONE_CATALOG = ("get_zone_catalog", "GET", "/zones/{zone_id}/catalog", 0)
    UPDATE_RESULT = ("post_update_result", "POST", "/update-results", 65_536)
    # v1.5.0 (A-112, TASK-572): la foto del episodio de la sombra, con su límite propio; 512 KB
    # desde v1.8.0, con los trozos originales cifrados (peor caso del contrato: 470 940 bytes).
    EPISODE_PHOTO = ("post_episode_photo", "POST", "/episode-photos", 524_288)

    @property
    def operation_id(self) -> str:
        return str(self.value[0])

    @property
    def method(self) -> str:
        return str(self.value[1])

    @property
    def relative_path(self) -> str:
        """La plantilla de ``ingest.yaml``, relativa a ``ingest_base_url``."""
        return str(self.value[2])

    @property
    def path(self) -> str:
        """La plantilla completa en la aplicación (``/api/nodes/...``)."""
        return NODE_PREFIX + self.relative_path

    @property
    def max_body_bytes(self) -> int:
        """Límite del cuerpo descomprimido; ``0``: la ruta no admite cuerpo."""
        return int(self.value[3])

    @property
    def mutual_tls(self) -> bool:
        """Toda ruta del contrato exige certificado salvo el alta (BR-GOB-62)."""
        return self is not NodeRoute.ENROLLMENT


def is_node_path(path: str) -> bool:
    """``True`` para ``/api/nodes`` y todo lo que cuelga de ``/api/nodes/`` (clase ``node``)."""
    return path == NODE_PREFIX or path.startswith(NODE_PREFIX + "/")


class NodeGate(Protocol):
    """Verificación previa común de una ruta del contrato (``node_api``, TASK-206).

    Lanza la excepción del rechazo; la cadena la responde como ``RejectionResponse``.
    """

    async def admit(self, request: Request, route: NodeRoute) -> None: ...


class Authorizer(Protocol):
    """Autorización de una petición para una clave (TASK-134 y TASK-125 la implementan).

    Lanza ``ApiError`` (``unauthenticated``, ``forbidden``, ``not_found``…) si no autoriza.
    """

    async def authorize(self, request: Request, permission: str) -> None: ...


class DenyAll:
    """Autorizador por defecto: sin sesión ni matriz instaladas, nadie pasa."""

    async def authorize(self, request: Request, permission: str) -> None:
        raise ApiError(ApiErrorCode.UNAUTHENTICATED)


AUTHORIZER_STATE_KEY: Final = "vigia_authorizer"


@dataclass(frozen=True, slots=True)
class RouteDeclaration:
    """Lo que declara una ruta: su clave o su entrada de una lista cerrada, y sus detail_code."""

    permission: str | None
    unauthenticated: UnauthenticatedRoute | None
    detail_codes: tuple[str, ...]
    session: SessionRoute | None = None
    node: NodeRoute | None = None
    """La entrada de ``NodeRoute`` de una ruta del contrato (A-51)."""

    @property
    def requires_session(self) -> bool:
        """La cadena construye el contexto de la sesión: clave de permiso o ``SessionRoute``."""
        return self.permission is not None or self.session is not None


class _Declared:
    """Dependencia marcada: FastAPI la llama en cada petición; la fábrica la busca al arrancar."""

    def __init__(self, declaration: RouteDeclaration) -> None:
        self.declaration = declaration

    def _chain_completed(self, request: Request) -> bool:
        """¿Pasó la petición por los diez eslabones, en orden, y resolvió esta misma ruta?"""
        state = request_state(request.scope)
        route = state.route
        return (
            tuple(state.trace) == MIDDLEWARE_CHAIN
            and route is not None
            and any(found is self.declaration for found in route.declarations)
        )

    async def __call__(self, request: Request) -> None:
        if not self._chain_completed(request):
            _log.error("petición sin la cadena de middleware completa: se deniega")
            raise ApiError(ApiErrorCode.INTERNAL_ERROR)
        if self.declaration.session is not None:
            if request_state(request.scope).session is None:
                raise ApiError(ApiErrorCode.UNAUTHENTICATED)
            return
        node = self.declaration.node
        if node is not None:
            gate = getattr(request.app.state, NODE_GATE_STATE_KEY, None)
            if gate is None:
                _log.error("ruta del contrato sin verificación de nodo instalada: se deniega")
                raise ApiError(ApiErrorCode.INTERNAL_ERROR)
            await gate.admit(request, node)
            return
        permission = self.declaration.permission
        if permission is None:
            return
        authorizer = getattr(request.app.state, AUTHORIZER_STATE_KEY, None)
        if authorizer is None:
            raise ApiError(ApiErrorCode.UNAUTHENTICATED)
        await authorizer.authorize(request, permission)


def requires(permission: str, *, detail_codes: Iterable[str] = ()) -> Any:
    """Dependencia que declara (y en la petición exige) la clave ``permission``."""
    return Depends(_Declared(RouteDeclaration(permission, None, tuple(detail_codes))))


def unauthenticated(route: UnauthenticatedRoute, *, detail_codes: Iterable[str] = ()) -> Any:
    """Dependencia que declara la ruta como entrada ``route`` de la lista cerrada."""
    if not isinstance(route, UnauthenticatedRoute):
        raise TypeError("route debe ser UnauthenticatedRoute")
    return Depends(_Declared(RouteDeclaration(None, route, tuple(detail_codes))))


def authenticated(route: SessionRoute, *, detail_codes: Iterable[str] = ()) -> Any:
    """Dependencia que declara la ruta como entrada ``route`` de las rutas de sesión."""
    if not isinstance(route, SessionRoute):
        raise TypeError("route debe ser SessionRoute")
    return Depends(_Declared(RouteDeclaration(None, None, tuple(detail_codes), session=route)))


def node_route(route: NodeRoute) -> Any:
    """Dependencia que declara la ruta como la entrada ``route`` del contrato (A-51)."""
    if not isinstance(route, NodeRoute):
        raise TypeError("route debe ser NodeRoute")
    return Depends(_Declared(RouteDeclaration(None, None, (), node=route)))


class _BodyLimit:
    """Dependencia marcada con el límite de cuerpo propio de una ruta; no hace nada al llamarla."""

    def __init__(self, max_bytes: int) -> None:
        self.max_bytes = max_bytes

    async def __call__(self) -> None:
        return None


def body_limit(max_bytes: int) -> Any:
    """Dependencia que declara el límite de cuerpo propio de la ruta (rutas del contrato)."""
    if type(max_bytes) is not int or not 1 <= max_bytes <= MAX_ROUTE_BODY_LIMIT_BYTES:
        raise ValueError(f"el límite de cuerpo debe ser de 1 a {MAX_ROUTE_BODY_LIMIT_BYTES} bytes")
    return Depends(_BodyLimit(max_bytes))


def _walk(dependant: Dependant | None) -> Iterator[Dependant]:
    if dependant is None:
        return
    yield dependant
    for child in dependant.dependencies:
        yield from _walk(child)


@dataclass(frozen=True, slots=True)
class DeclaredRoute:
    """Una ruta efectiva de la aplicación (con el prefijo y las dependencias de su inclusión)."""

    path: str
    methods: frozenset[str]
    is_api_route: bool
    declarations: tuple[RouteDeclaration, ...]
    body_limits: tuple[int, ...] = ()
    """Límites de cuerpo propios declarados (``body_limit``); como mucho uno es válido."""
    navigation_only: bool = False
    """La ruta solo coincide con navegaciones a pantallas (``shared.api.static``)."""
    route: BaseRoute | None = field(default=None, compare=False, repr=False)
    """La ruta original de FastAPI o Starlette."""


def iter_declared_routes(routes: Sequence[BaseRoute]) -> Iterator[DeclaredRoute]:
    """Rutas efectivas de ``routes``, también las de enrutadores incluidos (FastAPI ≥ 0.140).

    Las declaraciones salen de la firma de la ruta, de su ``dependencies=`` y de las
    dependencias de cada ``include_router`` que la contiene; una misma declaración cuenta una vez.
    """
    for context in iter_route_contexts(routes):
        original = context.original_route
        found: dict[int, RouteDeclaration] = {}
        limits: dict[int, int] = {}
        dependants = [original.dependant if isinstance(original, APIRoute) else None]
        effective = getattr(context, "dependant", None)
        if effective is not None and effective is not dependants[0]:
            dependants.append(effective)
        for dependant in dependants:
            for node in _walk(dependant):
                if isinstance(node.call, _Declared):
                    found.setdefault(id(node.call), node.call.declaration)
                elif isinstance(node.call, _BodyLimit):
                    limits.setdefault(id(node.call), node.call.max_bytes)
        yield DeclaredRoute(
            path=str(context.path or getattr(original, "path", "") or "?"),
            methods=frozenset(context.methods or ()),
            is_api_route=isinstance(original, APIRoute),
            declarations=tuple(found.values()),
            body_limits=tuple(limits.values()),
            navigation_only=_is_navigation_route(original),
            route=original,
        )


def _is_navigation_route(route: BaseRoute) -> bool:
    """La ruta de pantallas de ``shared.api.static``, reconocida por su clase exacta (VIG-78)."""
    # Importación diferida: ``shared.api.static`` importa este módulo para declararse.
    from vigia_platform.shared.api.static import is_navigation_route

    return is_navigation_route(route)


def _route_problems(
    route: DeclaredRoute,
    known_permissions: Collection[str],
    detail_codes: DetailCodeRegistry,
) -> list[str]:
    methods = sorted(route.methods)
    where = f"{'/'.join(methods) or '?'} {route.path}"
    declarations = route.declarations
    if not declarations and is_node_path(route.path):
        return [
            f"la ruta {where} está bajo {NODE_PREFIX} y no declara node_route: las rutas del "
            "contrato se declaran con NodeRoute (A-51)"
        ]
    if not declarations:
        return [
            f"la ruta {where} no declara su clave de permiso ni está en la lista pública "
            "cerrada (BR-NUC-91)"
        ]
    if len(declarations) > 1:
        return [f"la ruta {where} tiene {len(declarations)} declaraciones; debe tener una"]
    declaration = declarations[0]
    problems: list[str] = []
    if len(route.body_limits) > 1:
        problems.append(f"la ruta {where} declara {len(route.body_limits)} límites de cuerpo")
    if is_node_path(route.path) and declaration.node is None:
        problems.append(
            f"la ruta {where} está bajo {NODE_PREFIX} y no declara node_route: las rutas del "
            "contrato se declaran con NodeRoute (A-51)"
        )
    if declaration.node is not None and route.body_limits:
        problems.append(
            f"la ruta {where} es del contrato: su límite de cuerpo es el de su NodeRoute"
        )
    if (declaration.unauthenticated is UnauthenticatedRoute.APP_SCREEN) != route.navigation_only:
        problems.append(
            f"la ruta {where}: «APP_SCREEN» solo se admite en la ruta de pantallas, que coincide "
            "únicamente con navegaciones (D-3)"
        )
    if declaration.permission is not None:
        key = declaration.permission
        if not isinstance(key, str) or PERMISSION_KEY.fullmatch(key) is None:
            problems.append(f"la ruta {where} declara una clave de permiso mal formada")
        elif key not in known_permissions:
            problems.append(
                f"la ruta {where} exige la clave «{key}», que no está en la matriz de permisos "
                "(BR-NUC-15)"
            )
    elif (entry := declaration.unauthenticated) is not None and (
        route.path != entry.path or set(methods) - {"HEAD"} != {entry.method}
    ):
        problems.append(
            f"la ruta {where} dice ser «{entry.name}» de la lista pública, que es "
            f"{entry.method} {entry.path}"
        )
    elif (session := declaration.session) is not None and (
        route.path != session.path or set(methods) - {"HEAD"} != {session.method}
    ):
        problems.append(
            f"la ruta {where} dice ser «{session.name}» de las rutas de sesión, que es "
            f"{session.method} {session.path}"
        )
    elif (node := declaration.node) is not None and (
        route.path != node.path or set(methods) - {"HEAD"} != {node.method}
    ):
        problems.append(
            f"la ruta {where} dice ser «{node.name}» de las rutas del contrato, que es "
            f"{node.method} {node.path}"
        )
    problems.extend(
        f"la ruta {where} responde el detail_code «{code}», que ninguna unidad registró"
        for code in declaration.detail_codes
        if code not in detail_codes
    )
    return problems


def check_routes(
    routes: Sequence[BaseRoute],
    known_permissions: Collection[str],
    detail_codes: DetailCodeRegistry,
    *,
    docs_enabled: bool,
) -> list[str]:
    """Problemas de declaración de ``routes`` (vacío si todas cumplen BR-NUC-91)."""
    problems: list[str] = []
    seen: set[UnauthenticatedRoute | SessionRoute | NodeRoute] = set()
    for route in iter_declared_routes(routes):
        if not route.is_api_route:
            if docs_enabled and route.path in _DOCS_PATHS and not route.declarations:
                continue
            problems.append(
                f"la ruta {route.path} no es una ruta de FastAPI con declaración de permiso "
                "(BR-NUC-91)"
            )
            continue
        problems.extend(_route_problems(route, known_permissions, detail_codes))
        for declaration in route.declarations[:1]:
            entry = declaration.unauthenticated or declaration.session or declaration.node
            if entry is not None and entry in seen:
                problems.append(f"la entrada «{entry.name}» de una lista cerrada está repetida")
            if entry is not None:
                seen.add(entry)
    return problems
