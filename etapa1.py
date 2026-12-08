# etapa1_clinica_lab_norte.py
from dataclasses import dataclass, field
from datetime import date, time, datetime
from enum import Enum
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse, parse_qs
import json
import os  
from typing import Dict, List


class EstadoOrden(str, Enum):
    PENDIENTE_PAGO = "PENDIENTE_PAGO"
    PENDIENTE_MUESTRA = "PENDIENTE_MUESTRA"
    CANCELADA = "CANCELADA"


class ErrorAgendaException(Exception):
    def __init__(self, mensaje: str, codigo_http: int = 400) -> None:
        super().__init__(mensaje)
        self.mensaje = mensaje
        self.codigo_http = codigo_http


@dataclass
class Sucursal:
    id_sucursal: str
    nombre: str
    direccion: str
    hora_apertura: time
    hora_cierre: time
    capacidad_simultanea: int = 1

    def esta_abierta_en(self, hora: time) -> bool:
        return self.hora_apertura <= hora < self.hora_cierre

    def to_dict(self) -> dict:
        return {
            "id_sucursal": self.id_sucursal,
            "nombre": self.nombre,
            "direccion": self.direccion,
            "hora_apertura": self.hora_apertura.strftime("%H:%M"),
            "hora_cierre": self.hora_cierre.strftime("%H:%M"),
            "capacidad_simultanea": self.capacidad_simultanea,
        }


@dataclass
class EstudioClinico:
    codigo_estudio: str
    nombre: str
    categoria: str
    precio: float
    horas_ayuno: int
    indicaciones_preparacion: str
    tiempo_entrega_horas: int

    def requiere_ayuno(self) -> bool:
        return self.horas_ayuno > 0

    def to_dict(self) -> dict:
        return {
            "codigo_estudio": self.codigo_estudio,
            "nombre": self.nombre,
            "categoria": self.categoria,
            "precio": self.precio,
            "requiere_ayuno": self.requiere_ayuno(),
            "horas_ayuno": self.horas_ayuno,
            "indicaciones_preparacion": self.indicaciones_preparacion,
            "tiempo_entrega_horas": self.tiempo_entrega_horas,
        }


@dataclass
class Paciente:
    id_paciente: str
    nombre_completo: str
    curp: str
    telefono: str
    correo: str

    def actualizar_contacto(self, telefono: str, correo: str) -> None:
        if telefono.strip():
            self.telefono = telefono.strip()
        if correo.strip():
            self.correo = correo.strip()

    def to_dict(self) -> dict:
        return {
            "id_paciente": self.id_paciente,
            "nombre_completo": self.nombre_completo,
            "curp": self.curp,
            "telefono": self.telefono,
            "correo": self.correo,
        }


@dataclass
class OrdenEstudio:
    folio: str
    paciente: Paciente
    sucursal: Sucursal
    fecha_cita: str
    hora_cita: str
    estudios: List[EstudioClinico] = field(default_factory=list)
    pagada: bool = False
    estado: EstadoOrden = EstadoOrden.PENDIENTE_PAGO
    total: float = 0.0
    fecha_creacion: str = field(
        default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    )

    def __post_init__(self) -> None:
        self.calcular_total()
        self.estado = (
            EstadoOrden.PENDIENTE_MUESTRA if self.pagada else EstadoOrden.PENDIENTE_PAGO
        )

    def calcular_total(self) -> float:
        self.total = round(sum(e.precio for e in self.estudios), 2)
        return self.total

    def ayuno_maximo_requerido(self) -> int:
        return max((e.horas_ayuno for e in self.estudios), default=0)

    def to_dict(self) -> dict:
        return {
            "folio": self.folio,
            "paciente": self.paciente.to_dict(),
            "sucursal": self.sucursal.nombre,
            "id_sucursal": self.sucursal.id_sucursal,
            "fecha_cita": self.fecha_cita,
            "hora_cita": self.hora_cita,
            "estudios": [e.to_dict() for e in self.estudios],
            "ayuno_maximo_horas": self.ayuno_maximo_requerido(),
            "pagada": self.pagada,
            "estado": self.estado.value,
            "total": self.total,
            "fecha_creacion": self.fecha_creacion,
        }


class CatalogoService:
    def __init__(self, estudios: List[EstudioClinico]) -> None:
        self._estudios: Dict[str, EstudioClinico] = {
            e.codigo_estudio: e for e in estudios
        }

    def listar_estudios(self, filtro: str = "") -> List[EstudioClinico]:
        termino = filtro.strip().lower()
        if not termino:
            return list(self._estudios.values())
        return [
            e
            for e in self._estudios.values()
            if termino in e.nombre.lower()
            or termino in e.categoria.lower()
            or termino in e.codigo_estudio.lower()
        ]

    def buscar_por_codigo(self, codigo: str) -> EstudioClinico:
        cod = codigo.strip().upper()
        if cod not in self._estudios:
            raise ErrorAgendaException(f"El estudio '{codigo}' no existe en el catálogo.", 404)
        return self._estudios[cod]


class AgendaService:
    def __init__(self, sucursales: List[Sucursal], catalogo: CatalogoService) -> None:
        self._sucursales: Dict[str, Sucursal] = {
            s.id_sucursal: s for s in sucursales
        }
        self._catalogo = catalogo
        self._pacientes_por_curp: Dict[str, Paciente] = {}
        self._ordenes: Dict[str, OrdenEstudio] = {}
        self._consecutivo = 0

    def listar_sucursales(self) -> List[Sucursal]:
        return list(self._sucursales.values())

    def _registrar_o_vincular_paciente(self, datos: dict) -> Paciente:
        nombre = datos.get("nombre_completo", "").strip()
        curp = datos.get("curp", "").strip().upper()
        telefono = datos.get("telefono", "").strip()
        correo = datos.get("correo", "").strip()

        if not nombre or not curp:
            raise ErrorAgendaException(
                "El nombre completo y la CURP del paciente son obligatorios.", 400
            )
        if len(curp) < 10:
            raise ErrorAgendaException(
                "La CURP ingresada no cumple con la longitud mínima válida.", 400
            )

        if curp in self._pacientes_por_curp:
            paciente = self._pacientes_por_curp[curp]
            paciente.actualizar_contacto(telefono, correo)
            return paciente

        nuevo = Paciente(
            id_paciente=f"PAC-{len(self._pacientes_por_curp) + 1:03d}",
            nombre_completo=nombre,
            curp=curp,
            telefono=telefono,
            correo=correo,
        )
        self._pacientes_por_curp[curp] = nuevo
        return nuevo

    def verificar_disponibilidad(
        self, id_sucursal: str, fecha_str: str, hora_str: str
    ) -> bool:
        sucursal = self._sucursales[id_sucursal]
        citas_activas = sum(
            1
            for o in self._ordenes.values()
            if o.sucursal.id_sucursal == id_sucursal
            and o.fecha_cita == fecha_str
            and o.hora_cita == hora_str
            and o.estado != EstadoOrden.CANCELADA
        )
        return citas_activas < sucursal.capacidad_simultanea

    def generar_folio(self, id_sucursal: str, anio: int) -> str:
        self._consecutivo += 1
        return f"CLN-{id_sucursal}-{anio}-{self._consecutivo:04d}"

    def agendar_orden(
        self,
        datos_paciente: dict,
        id_sucursal: str,
        fecha_cita: str,
        hora_cita: str,
        codigos_estudios: List[str],
        pagada: bool = False,
    ) -> OrdenEstudio:
        suc_key = id_sucursal.strip().upper()
        if suc_key not in self._sucursales:
            raise ErrorAgendaException("La sucursal seleccionada no es válida.", 400)

        if not codigos_estudios:
            raise ErrorAgendaException(
                "Debe seleccionar al menos un estudio clínico para generar la orden.", 400
            )

        try:
            fecha_obj = date.fromisoformat(fecha_cita.strip())
            partes_hora = hora_cita.strip().split(":")
            if len(partes_hora) != 2:
                raise ValueError()
            hora_obj = time(int(partes_hora[0]), int(partes_hora[1]))
        except ValueError:
            raise ErrorAgendaException(
                "Formato de fecha (YYYY-MM-DD) u hora (HH:MM) inválido.", 400
            )

        if fecha_obj < date.today():
            raise ErrorAgendaException(
                "No es posible agendar citas en fechas anteriores al día de hoy.", 400
            )

        sucursal = self._sucursales[suc_key]
        if not sucursal.esta_abierta_en(hora_obj):
            raise ErrorAgendaException(
                f"Horario fuera de servicio. {sucursal.nombre} atiende de "
                f"{sucursal.hora_apertura.strftime('%H:%M')} a {sucursal.hora_cierre.strftime('%H:%M')}.",
                400,
            )

        hora_norm = hora_obj.strftime("%H:%M")
        fecha_norm = fecha_obj.isoformat()
        if not self.verificar_disponibilidad(suc_key, fecha_norm, hora_norm):
            raise ErrorAgendaException(
                "Horario empalmado: el turno seleccionado ya se encuentra ocupado en esta sucursal.",
                409,
            )

        estudios_unicos = list(dict.fromkeys(codigos_estudios))
        estudios = [self._catalogo.buscar_por_codigo(c) for c in estudios_unicos]
        paciente = self._registrar_o_vincular_paciente(datos_paciente)
        folio = self.generar_folio(suc_key, fecha_obj.year)

        orden = OrdenEstudio(
            folio=folio,
            paciente=paciente,
            sucursal=sucursal,
            fecha_cita=fecha_norm,
            hora_cita=hora_norm,
            estudios=estudios,
            pagada=pagada,
        )
        self._ordenes[folio] = orden
        return orden

    def listar_ordenes(self) -> List[OrdenEstudio]:
        return list(self._ordenes.values())


class OrdenController:
    def __init__(
        self, catalogo_service: CatalogoService, agenda_service: AgendaService
    ) -> None:
        self._catalogo_service = catalogo_service
        self._agenda_service = agenda_service

    def consultar_catalogo(self, filtro: str = "") -> List[dict]:
        return [e.to_dict() for e in self._catalogo_service.listar_estudios(filtro)]

    def consultar_sucursales(self) -> List[dict]:
        return [s.to_dict() for s in self._agenda_service.listar_sucursales()]

    def crear_orden(self, payload: dict) -> dict:
        orden = self._agenda_service.agendar_orden(
            datos_paciente=payload.get("paciente", {}),
            id_sucursal=payload.get("id_sucursal", ""),
            fecha_cita=payload.get("fecha_cita", ""),
            hora_cita=payload.get("hora_cita", ""),
            codigos_estudios=payload.get("codigos_estudios", []),
            pagada=bool(payload.get("pagada", False)),
        )
        return orden.to_dict()

    def consultar_ordenes(self) -> List[dict]:
        return [o.to_dict() for o in self._agenda_service.listar_ordenes()]


CATALOGO_SERVICE = CatalogoService(
    [
        EstudioClinico(
            "BH-01",
            "Biometría Hemática Completa",
            "Hematología",
            280.00,
            4,
            "Ayuno mínimo de 4 horas; evitar ejercicio físico intenso 24 horas antes.",
            6,
        ),
        EstudioClinico(
            "QS-06",
            "Química Sanguínea de 6 Elementos",
            "Bioquímica",
            490.00,
            8,
            "Ayuno estricto de 8 a 12 horas. Se permite ingerir únicamente agua natural.",
            12,
        ),
        EstudioClinico(
            "EGO-01",
            "Examen General de Orina",
            "Uroanálisis",
            190.00,
            0,
            "No requiere ayuno. Recolectar la primera orina de la mañana en frasco estéril.",
            4,
        ),
        EstudioClinico(
            "PT-01",
            "Perfil Tiroideo (TSH, T3, T4)",
            "Endocrinología",
            750.00,
            4,
            "Ayuno de 4 horas. Acudir antes de tomar medicamento tiroideo si aplica.",
            24,
        ),
    ]
)

AGENDA_SERVICE = AgendaService(
    [
        Sucursal(
            "NORTE",
            "Sucursal Norte (Blvd. V. Carranza)",
            "Blvd. Venustiano Carranza 2410",
            time(7, 0),
            time(19, 0),
            capacidad_simultanea=1,
        ),
        Sucursal(
            "CENTRO",
            "Sucursal Centro (Allende)",
            "Calle Ignacio Allende 415",
            time(7, 0),
            time(18, 0),
            capacidad_simultanea=1,
        ),
    ],
    CATALOGO_SERVICE,
)

CONTROLLER = OrdenController(CATALOGO_SERVICE, AGENDA_SERVICE)

HTML_ETAPA_1 = """<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Clínica Lab Norte — Etapa 1</title>
<style>
  body { font-family: 'Segoe UI', Arial, sans-serif; margin: 0; background: #f1f5f9; color: #1e293b; }
  header { background: #0f3d68; color: #fff; padding: 18px 32px; }
  header h1 { margin: 0; font-size: 20px; }
  header p { margin: 4px 0 0; font-size: 13px; color: #cbd5e1; }
  main { max-width: 1140px; margin: 24px auto; padding: 0 16px; display: grid; gap: 20px; }
  .grid-2 { display: grid; grid-template-columns: 1.1fr 0.9fr; gap: 20px; }
  @media (max-width: 860px) { .grid-2 { grid-template-columns: 1fr; } }
  .card { background: #fff; border-radius: 8px; padding: 20px; box-shadow: 0 2px 8px rgba(15,23,42,.06); }
  h2 { margin: 0 0 14px; color: #0f3d68; font-size: 17px; border-bottom: 2px solid #e2e8f0; padding-bottom: 8px; }
  label { display: block; font-weight: 600; font-size: 13px; margin: 10px 0 4px; }
  input, select { width: 100%; padding: 8px 10px; border: 1px solid #cbd5e1; border-radius: 5px; box-sizing: border-box; font-size: 14px; }
  button { background: #0f3d68; color: #fff; border: none; padding: 9px 14px; border-radius: 5px; cursor: pointer; font-weight: 600; font-size: 13px; }
  button:hover { background: #17528a; }
  button.btn-sec { background: #0d9488; }
  button.btn-sec:hover { background: #0f766e; }
  table { width: 100%; border-collapse: collapse; margin-top: 12px; font-size: 13px; }
  th, td { border: 1px solid #e2e8f0; padding: 8px 10px; text-align: left; }
  th { background: #f8fafc; color: #334155; }
  .ficha-prep { margin-top: 14px; padding: 12px; background: #eff6ff; border-left: 4px solid #2563eb; border-radius: 4px; font-size: 13px; display: none; }
  .alerta { padding: 10px 12px; border-radius: 5px; margin-top: 12px; font-size: 13px; display: none; }
  .alerta.err { background: #fef2f2; color: #991b1b; border: 1px solid #fecaca; }
  .alerta.ok { background: #f0fdf4; color: #166534; border: 1px solid #bbf7d0; }
  .badge { padding: 3px 8px; border-radius: 12px; font-size: 11px; font-weight: 700; }
  .badge-muestra { background: #dcfce7; color: #166534; }
  .badge-pago { background: #fef3c7; color: #92400e; }
  .check-list { border: 1px solid #cbd5e1; border-radius: 5px; padding: 8px 10px; max-height: 145px; overflow-y: auto; background: #f8fafc; }
  .check-item { display: flex; align-items: center; gap: 8px; margin: 5px 0; font-size: 13px; font-weight: normal; }
  .check-item input { width: auto; margin: 0; }
</style>
</head>
<body>
<header>
  <h1>CLÍNICA LAB NORTE — Etapa 1</h1>
  <p>Catálogo de Estudios, Agendamiento de Citas y Registro de Orden</p>
</header>
<main>
  <div class="grid-2">
    <section class="card">
      <h2>1. Catálogo de Estudios y Preparación (CU-01)</h2>
      <input id="txtBuscar" placeholder="Filtrar por código, estudio o categoría..." oninput="cargarCatalogo()">
      <table>
        <thead>
          <tr><th>Código</th><th>Análisis Clínico</th><th>Precio</th><th>Ayuno</th><th>Acción</th></tr>
        </thead>
        <tbody id="tbodyCatalogo"></tbody>
      </table>
      <div id="fichaPreparacion" class="ficha-prep"></div>
    </section>

    <section class="card">
      <h2>2. Agendar Cita y Generar Orden (CU-02)</h2>
      <label>Nombre Completo del Paciente *</label>
      <input id="pacNombre" placeholder="Ej. Ana Sofía Morales Díaz">
      <div style="display:grid; grid-template-columns:1fr 1fr; gap:10px;">
        <div>
          <label>CURP *</label>
          <input id="pacCurp" placeholder="18 caracteres" maxlength="18">
        </div>
        <div>
          <label>Teléfono</label>
          <input id="pacTel" placeholder="8441234567">
        </div>
      </div>
      <label>Correo Electrónico</label>
      <input id="pacCorreo" type="email" placeholder="paciente@correo.com">

      <label>Sucursal *</label>
      <select id="selSucursal"></select>

      <div style="display:grid; grid-template-columns:1fr 1fr; gap:10px;">
        <div>
          <label>Fecha de Cita *</label>
          <input id="fechaCita" type="date">
        </div>
        <div>
          <label>Hora de Cita *</label>
          <input id="horaCita" type="time" value="08:00">
        </div>
      </div>

      <label>Estudios Solicitados *</label>
      <div id="listaCheckEstudios" class="check-list"></div>

      <label style="display:flex; align-items:center; gap:8px; margin-top:12px;">
        <input id="chkPagada" type="checkbox" checked style="width:auto;">
        Orden liquidada en caja (inicia en PENDIENTE_MUESTRA)
      </label>

      <button style="width:100%; margin-top:14px;" onclick="generarOrden()">Confirmar y Generar Orden</button>
      <div id="msgOrden" class="alerta"></div>
    </section>
  </div>

  <section class="card">
    <h2>3. Órdenes Registradas en el Sistema</h2>
    <table>
      <thead>
        <tr>
          <th>Folio Único</th>
          <th>Paciente (CURP)</th>
          <th>Sucursal</th>
          <th>Fecha y Hora</th>
          <th>Estudios</th>
          <th>Ayuno Máx.</th>
          <th>Total</th>
          <th>Estado Inicial</th>
        </tr>
      </thead>
      <tbody id="tbodyOrdenes"></tbody>
    </table>
  </section>
</main>

<script>
let CATALOGO_CACHE = [];

function setFechaHoy() {
  const hoy = new Date();
  const yyyy = hoy.getFullYear();
  const mm = String(hoy.getMonth() + 1).padStart(2, '0');
  const dd = String(hoy.getDate()).padStart(2, '0');
  document.getElementById('fechaCita').value = `${yyyy}-${mm}-${dd}`;
}

async function cargarSucursales() {
  const res = await fetch('/api/sucursales');
  const sucursales = await res.json();
  document.getElementById('selSucursal').innerHTML = sucursales.map(s =>
    `<option value="${s.id_sucursal}">${s.nombre} (${s.hora_apertura} - ${s.hora_cierre})</option>`
  ).join('');
}

async function cargarCatalogo() {
  const q = document.getElementById('txtBuscar').value;
  const res = await fetch('/api/catalogo?q=' + encodeURIComponent(q));
  const estudios = await res.json();
  if (!q) {
    CATALOGO_CACHE = estudios;
    renderCheckEstudios(estudios);
  }
  const tbody = document.getElementById('tbodyCatalogo');
  if (!estudios.length) {
    tbody.innerHTML = '<tr><td colspan="5">No se encontraron estudios clínicos para el criterio ingresado.</td></tr>';
    return;
  }
  tbody.innerHTML = estudios.map(e => `
    <tr>
      <td><b>${e.codigo_estudio}</b></td>
      <td>${e.nombre}<br><small style="color:#64748b;">${e.categoria}</small></td>
      <td>$${e.precio.toFixed(2)}</td>
      <td>${e.requiere_ayuno ? e.horas_ayuno + ' hrs' : 'Sin ayuno'}</td>
      <td><button class="btn-sec" onclick="verPreparacion('${e.codigo_estudio}')">Preparación</button></td>
    </tr>
  `).join('');
}

function renderCheckEstudios(estudios) {
  document.getElementById('listaCheckEstudios').innerHTML = estudios.map(e => `
    <label class="check-item">
      <input type="checkbox" value="${e.codigo_estudio}" id="chk_${e.codigo_estudio}">
      <span><b>${e.codigo_estudio}</b> - ${e.nombre} ($${e.precio.toFixed(2)})</span>
    </label>
  `).join('');
}

function verPreparacion(codigo) {
  const est = CATALOGO_CACHE.find(x => x.codigo_estudio === codigo);
  if (!est) return;
  const box = document.getElementById('fichaPreparacion');
  box.style.display = 'block';
  box.innerHTML = `
    <strong>Ficha de Preparación — ${est.nombre} (${est.codigo_estudio})</strong><br>
    <b>Ayuno:</b> ${est.requiere_ayuno ? est.horas_ayuno + ' horas requeridas' : 'No requiere ayuno previo'}<br>
    <b>Indicaciones:</b> ${est.indicaciones_preparacion}<br>
    <b>Tiempo estimado de entrega:</b> ${est.tiempo_entrega_horas} horas<br>
    <button style="margin-top:8px;" onclick="preseleccionarEstudio('${est.codigo_estudio}')">Seleccionar para cita</button>
  `;
}

function preseleccionarEstudio(codigo) {
  const chk = document.getElementById('chk_' + codigo);
  if (chk) chk.checked = true;
}

async function generarOrden() {
  const msg = document.getElementById('msgOrden');
  msg.style.display = 'none';

  const seleccionados = Array.from(
    document.querySelectorAll('#listaCheckEstudios input:checked')
  ).map(el => el.value);

  const payload = {
    id_sucursal: document.getElementById('selSucursal').value,
    fecha_cita: document.getElementById('fechaCita').value,
    hora_cita: document.getElementById('horaCita').value,
    codigos_estudios: seleccionados,
    pagada: document.getElementById('chkPagada').checked,
    paciente: {
      nombre_completo: document.getElementById('pacNombre').value,
      curp: document.getElementById('pacCurp').value,
      telefono: document.getElementById('pacTel').value,
      correo: document.getElementById('pacCorreo').value
    }
  };

  const res = await fetch('/api/ordenes', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload)
  });
  const data = await res.json();

  msg.style.display = 'block';
  if (!res.ok) {
    msg.className = 'alerta err';
    msg.innerText = data.error;
    return;
  }

  msg.className = 'alerta ok';
  msg.innerHTML = `Orden generada correctamente. Folio: <b>${data.folio}</b> | Estado: <b>${data.estado}</b> | Total: <b>$${data.total.toFixed(2)}</b>`;
  cargarOrdenes();
}

async function cargarOrdenes() {
  const res = await fetch('/api/ordenes');
  const ordenes = await res.json();
  const tbody = document.getElementById('tbodyOrdenes');
  if (!ordenes.length) {
    tbody.innerHTML = '<tr><td colspan="8">Aún no hay órdenes registradas.</td></tr>';
    return;
  }
  tbody.innerHTML = ordenes.map(o => `
    <tr>
      <td><b>${o.folio}</b></td>
      <td>${o.paciente.nombre_completo}<br><small>${o.paciente.curp}</small></td>
      <td>${o.sucursal}</td>
      <td>${o.fecha_cita} ${o.hora_cita}</td>
      <td>${o.estudios.map(e => e.codigo_estudio).join(', ')}</td>
      <td>${o.ayuno_maximo_horas > 0 ? o.ayuno_maximo_horas + ' hrs' : 'Sin ayuno'}</td>
      <td>$${o.total.toFixed(2)}</td>
      <td><span class="badge ${o.pagada ? 'badge-muestra' : 'badge-pago'}">${o.estado}</span></td>
    </tr>
  `).join('');
}

setFechaHoy();
cargarSucursales();
cargarCatalogo();
cargarOrdenes();
</script>
</body>
</html>
"""


class Etapa1HTTPHandler(BaseHTTPRequestHandler):
    def _enviar_json(self, status: int, data: dict | list) -> None:
        cuerpo = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def _leer_json(self) -> dict:
        longitud = int(self.headers.get("Content-Length", 0))
        if longitud == 0:
            return {}
        return json.loads(self.rfile.read(longitud).decode("utf-8"))

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/":
            contenido = HTML_ETAPA_1.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(contenido)))
            self.end_headers()
            self.wfile.write(contenido)
        elif parsed.path == "/api/catalogo":
            filtro = parse_qs(parsed.query).get("q", [""])[0]
            self._enviar_json(200, CONTROLLER.consultar_catalogo(filtro))
        elif parsed.path == "/api/sucursales":
            self._enviar_json(200, CONTROLLER.consultar_sucursales())
        elif parsed.path == "/api/ordenes":
            self._enviar_json(200, CONTROLLER.consultar_ordenes())
        else:
            self._enviar_json(404, {"error": "Endpoint no encontrado."})

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/ordenes":
            try:
                self._enviar_json(201, CONTROLLER.crear_orden(self._leer_json()))
            except ErrorAgendaException as ex:
                self._enviar_json(ex.codigo_http, {"error": ex.mensaje})
        else:
            self._enviar_json(404, {"error": "Endpoint no encontrado."})



if __name__ == "__main__":
    puerto = int(os.environ.get("PORT", 8080))
    servidor = HTTPServer(("0.0.0.0", puerto), Etapa1HTTPHandler)
    print(f"Clínica Lab Norte (Etapa 1) ejecutándose en el puerto {puerto}")
    servidor.serve_forever()