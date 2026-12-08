# etapa2.py
# Clínica Lab Norte — Etapa 2: Recepción de Muestra, Procesamiento, Validación y Pruebas Unitarias
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse
import io
import json
import os
import sys
from typing import Dict, List, Optional, Set
import unittest


# ==============================================================================
# 1. ENUMERACIONES, EXCEPCIONES Y MÁQUINA DE ESTADOS (ETAPA 2)
# ==============================================================================
class EstadoOrden(str, Enum):
    PENDIENTE_PAGO = "PENDIENTE_PAGO"
    PENDIENTE_MUESTRA = "PENDIENTE_MUESTRA"
    MUESTRA_TOMADA = "MUESTRA_TOMADA"
    EN_PROCESO = "EN_PROCESO"
    RESULTADOS_CAPTURADOS = "RESULTADOS_CAPTURADOS"
    VALIDADO = "VALIDADO"
    LIBERADO = "LIBERADO"
    CANCELADA = "CANCELADA"


class ReglaNegocioException(Exception):
    def __init__(self, mensaje: str, codigo_http: int = 400) -> None:
        super().__init__(mensaje)
        self.mensaje = mensaje
        self.codigo_http = codigo_http


class MaquinaEstadosOrden:
    TRANSICIONES_VALIDAS: Dict[EstadoOrden, Set[EstadoOrden]] = {
        EstadoOrden.PENDIENTE_PAGO: {
            EstadoOrden.PENDIENTE_MUESTRA,
            EstadoOrden.CANCELADA,
        },
        EstadoOrden.PENDIENTE_MUESTRA: {
            EstadoOrden.MUESTRA_TOMADA,
            EstadoOrden.CANCELADA,
        },
        EstadoOrden.MUESTRA_TOMADA: {
            EstadoOrden.EN_PROCESO,
        },
        EstadoOrden.EN_PROCESO: {
            EstadoOrden.RESULTADOS_CAPTURADOS,
        },
        EstadoOrden.RESULTADOS_CAPTURADOS: {
            EstadoOrden.VALIDADO,
            EstadoOrden.EN_PROCESO,
        },
        EstadoOrden.VALIDADO: {
            EstadoOrden.LIBERADO,
        },
        EstadoOrden.LIBERADO: set(),
        EstadoOrden.CANCELADA: set(),
    }

    @classmethod
    def validar_transicion(
        cls, actual: EstadoOrden, siguiente: EstadoOrden
    ) -> None:
        permitidos = cls.TRANSICIONES_VALIDAS.get(actual, set())
        if siguiente not in permitidos:
            raise ReglaNegocioException(
                f"Transición de estado inválida: no se puede pasar de '{actual.value}' a '{siguiente.value}'.",
                409,
            )


# ==============================================================================
# 2. ENTIDADES DEL MODELO DE DOMINIO (ETAPA 2)
# ==============================================================================
@dataclass
class UsuarioInterno:
    id_usuario: str
    nombre: str
    correo: str
    activo: bool = True

    def get_rol(self) -> str:
        return "INTERNO"

    def to_dict(self) -> dict:
        return {
            "id_usuario": self.id_usuario,
            "nombre": self.nombre,
            "correo": self.correo,
            "rol": self.get_rol(),
            "activo": self.activo,
        }


@dataclass
class Recepcionista(UsuarioInterno):
    turno: str = "MATUTINO"
    sucursal: str = "NORTE"

    def get_rol(self) -> str:
        return "RECEPCIONISTA"


@dataclass
class Quimico(UsuarioInterno):
    cedula_profesional: str = ""
    especialidad: str = "Análisis Clínicos"

    def puede_validar(self) -> bool:
        return self.activo and bool(self.cedula_profesional.strip())

    def get_rol(self) -> str:
        return "QUIMICO"

    def to_dict(self) -> dict:
        data = super().to_dict()
        data["cedula_profesional"] = self.cedula_profesional
        return data


@dataclass
class Muestra:
    codigo_muestra: str
    folio_orden: str
    tipo_muestra: str
    recibida_por: Recepcionista
    fecha_recepcion: str = field(
        default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    )
    observaciones: str = ""

    def generar_etiqueta(self) -> str:
        return f"[{self.codigo_muestra}] Orden: {self.folio_orden} | {self.tipo_muestra}"

    def to_dict(self) -> dict:
        return {
            "codigo_muestra": self.codigo_muestra,
            "folio_orden": self.folio_orden,
            "tipo_muestra": self.tipo_muestra,
            "recibida_por": self.recibida_por.nombre,
            "fecha_recepcion": self.fecha_recepcion,
            "observaciones": self.observaciones,
            "etiqueta": self.generar_etiqueta(),
        }


@dataclass
class DetalleResultado:
    parametro: str
    valor_medido: str
    unidad: str
    rango_referencia: str
    fuera_de_rango: bool = False

    def to_dict(self) -> dict:
        return {
            "parametro": self.parametro,
            "valor_medido": self.valor_medido,
            "unidad": self.unidad,
            "rango_referencia": self.rango_referencia,
            "fuera_de_rango": self.fuera_de_rango,
        }


@dataclass
class ResultadoEstudio:
    codigo_estudio: str
    nombre_estudio: str
    detalles: List[DetalleResultado] = field(default_factory=list)
    observaciones_clinicas: str = ""
    validado: bool = False
    validado_por: Optional[Quimico] = None
    fecha_validacion: Optional[str] = None

    def agregar_detalle(self, detalle: DetalleResultado) -> None:
        if self.validado:
            raise ReglaNegocioException(
                "No es posible modificar un resultado que ya fue validado.", 409
            )
        self.detalles.append(detalle)

    def validar_formalmente(self, quimico: Quimico) -> None:
        if not isinstance(quimico, Quimico) or not quimico.puede_validar():
            raise ReglaNegocioException(
                "Solo un Químico activo con cédula profesional puede validar resultados.",
                403,
            )
        if not self.detalles:
            raise ReglaNegocioException(
                f"El estudio '{self.codigo_estudio}' no cuenta con parámetros capturados.",
                400,
            )
        self.validado = True
        self.validado_por = quimico
        self.fecha_validacion = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def to_dict(self) -> dict:
        return {
            "codigo_estudio": self.codigo_estudio,
            "nombre_estudio": self.nombre_estudio,
            "detalles": [d.to_dict() for d in self.detalles],
            "observaciones_clinicas": self.observaciones_clinicas,
            "validado": self.validado,
            "validado_por": self.validado_por.nombre if self.validado_por else None,
            "cedula_validador": (
                self.validado_por.cedula_profesional if self.validado_por else None
            ),
            "fecha_validacion": self.fecha_validacion,
        }


@dataclass
class OrdenEstudio:
    folio: str
    nombre_paciente: str
    sucursal: str
    estudios: Dict[str, str]  # codigo_estudio -> nombre_estudio
    pagada: bool = True
    estado: EstadoOrden = EstadoOrden.PENDIENTE_MUESTRA
    muestra: Optional[Muestra] = None
    resultados: Dict[str, ResultadoEstudio] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.estado in {EstadoOrden.PENDIENTE_PAGO, EstadoOrden.PENDIENTE_MUESTRA}:
            self.estado = (
                EstadoOrden.PENDIENTE_MUESTRA
                if self.pagada
                else EstadoOrden.PENDIENTE_PAGO
            )

    def cambiar_estado(self, nuevo_estado: EstadoOrden) -> None:
        MaquinaEstadosOrden.validar_transicion(self.estado, nuevo_estado)
        self.estado = nuevo_estado

    def todos_resultados_validados(self) -> bool:
        if not self.estudios or len(self.resultados) < len(self.estudios):
            return False
        return all(
            cod in self.resultados and self.resultados[cod].validado
            for cod in self.estudios
        )

    def to_dict(self) -> dict:
        return {
            "folio": self.folio,
            "nombre_paciente": self.nombre_paciente,
            "sucursal": self.sucursal,
            "estudios": self.estudios,
            "pagada": self.pagada,
            "estado": self.estado.value,
            "muestra": self.muestra.to_dict() if self.muestra else None,
            "todos_validados": self.todos_resultados_validados(),
            "resultados": {k: v.to_dict() for k, v in self.resultados.items()},
        }


# ==============================================================================
# 3. SERVICIO OPERATIVO DE LABORATORIO Y CONTROLADOR (ETAPA 2)
# ==============================================================================
class LaboratorioService:
    def __init__(self) -> None:
        self._ordenes: Dict[str, OrdenEstudio] = {}
        self._personal: Dict[str, UsuarioInterno] = {}

    def registrar_personal(self, usuario: UsuarioInterno) -> None:
        self._personal[usuario.id_usuario] = usuario

    def listar_personal(self) -> List[UsuarioInterno]:
        return list(self._personal.values())

    def obtener_usuario(self, id_usuario: str) -> UsuarioInterno:
        uid = id_usuario.strip()
        if uid not in self._personal:
            raise ReglaNegocioException("Usuario interno no identificado.", 401)
        return self._personal[uid]

    def registrar_orden(self, orden: OrdenEstudio) -> None:
        self._ordenes[orden.folio] = orden

    def listar_ordenes(self) -> List[OrdenEstudio]:
        return list(self._ordenes.values())

    def obtener_orden(self, folio: str) -> OrdenEstudio:
        f = folio.strip().upper()
        if not f:
            raise ReglaNegocioException("Debe ingresar el folio de la orden.", 400)
        if f not in self._ordenes:
            raise ReglaNegocioException(
                f"La orden con folio '{f}' no existe en el sistema.", 404
            )
        return self._ordenes[f]

    def confirmar_pago(self, folio: str, id_usuario: str) -> OrdenEstudio:
        usuario = self.obtener_usuario(id_usuario)
        if not isinstance(usuario, Recepcionista):
            raise ReglaNegocioException(
                "Solo un usuario con rol RECEPCIONISTA puede confirmar pagos en caja.",
                403,
            )
        orden = self.obtener_orden(folio)
        if orden.estado != EstadoOrden.PENDIENTE_PAGO:
            raise ReglaNegocioException(
                f"La orden '{orden.folio}' no tiene pago pendiente (estado actual: {orden.estado.value}).",
                409,
            )
        orden.cambiar_estado(EstadoOrden.PENDIENTE_MUESTRA)
        orden.pagada = True
        return orden

    def registrar_muestra(
        self,
        folio: str,
        tipo_muestra: str,
        id_recepcionista: str,
        observaciones: str = "",
    ) -> Muestra:
        usuario = self.obtener_usuario(id_recepcionista)
        if not isinstance(usuario, Recepcionista):
            raise ReglaNegocioException(
                "Solo un usuario con rol RECEPCIONISTA puede registrar recepción de muestras.",
                403,
            )
        orden = self.obtener_orden(folio)
        orden.cambiar_estado(EstadoOrden.MUESTRA_TOMADA)

        muestra = Muestra(
            codigo_muestra=f"MUE-{orden.folio}-01",
            folio_orden=orden.folio,
            tipo_muestra=tipo_muestra.strip() or "Sangre Venosa (Tubo Lila EDTA)",
            recibida_por=usuario,
            observaciones=observaciones.strip(),
        )
        orden.muestra = muestra
        return muestra

    def iniciar_procesamiento(self, folio: str, id_quimico: str) -> OrdenEstudio:
        usuario = self.obtener_usuario(id_quimico)
        if not isinstance(usuario, Quimico):
            raise ReglaNegocioException(
                "Solo un usuario con rol QUIMICO puede ejecutar operaciones de laboratorio.",
                403,
            )
        orden = self.obtener_orden(folio)
        orden.cambiar_estado(EstadoOrden.EN_PROCESO)
        return orden

    def capturar_resultado(
        self,
        folio: str,
        id_quimico: str,
        codigo_estudio: str,
        parametro: str,
        valor_medido: str,
        unidad: str,
        rango_referencia: str,
        fuera_de_rango: bool = False,
        observaciones_clinicas: str = "",
    ) -> OrdenEstudio:
        usuario = self.obtener_usuario(id_quimico)
        if not isinstance(usuario, Quimico):
            raise ReglaNegocioException(
                "Solo un usuario con rol QUIMICO puede ejecutar operaciones de laboratorio.",
                403,
            )
        orden = self.obtener_orden(folio)
        if orden.estado not in {
            EstadoOrden.EN_PROCESO,
            EstadoOrden.RESULTADOS_CAPTURADOS,
        }:
            raise ReglaNegocioException(
                "La orden debe estar en estado EN_PROCESO o RESULTADOS_CAPTURADOS para capturar resultados.",
                409,
            )

        cod = codigo_estudio.strip().upper()
        if cod not in orden.estudios:
            raise ReglaNegocioException(
                f"El estudio '{cod}' no pertenece a la orden '{orden.folio}'.", 400
            )

        if (
            not parametro.strip()
            or not valor_medido.strip()
            or not unidad.strip()
            or not rango_referencia.strip()
        ):
            raise ReglaNegocioException(
                "Los campos parámetro, valor medido, unidad y rango de referencia son obligatorios.",
                400,
            )

        resultado = orden.resultados.get(cod)
        if resultado is None or resultado.validado:
            resultado = ResultadoEstudio(
                codigo_estudio=cod,
                nombre_estudio=orden.estudios[cod],
                observaciones_clinicas=observaciones_clinicas.strip(),
                validado=False,
            )
            orden.resultados[cod] = resultado
        else:
            resultado.observaciones_clinicas = observaciones_clinicas.strip()

        resultado.agregar_detalle(
            DetalleResultado(
                parametro=parametro.strip(),
                valor_medido=valor_medido.strip(),
                unidad=unidad.strip(),
                rango_referencia=rango_referencia.strip(),
                fuera_de_rango=bool(fuera_de_rango),
            )
        )

        if set(orden.estudios.keys()).issubset(set(orden.resultados.keys())):
            if orden.estado == EstadoOrden.EN_PROCESO:
                orden.cambiar_estado(EstadoOrden.RESULTADOS_CAPTURADOS)

        return orden

    def validar_resultados(self, folio: str, id_quimico: str) -> OrdenEstudio:
        usuario = self.obtener_usuario(id_quimico)
        if not isinstance(usuario, Quimico):
            raise ReglaNegocioException(
                "Solo un usuario con rol QUIMICO puede ejecutar operaciones de laboratorio.",
                403,
            )
        orden = self.obtener_orden(folio)
        faltantes = [
            cod for cod in orden.estudios.keys() if cod not in orden.resultados
        ]
        if faltantes:
            raise ReglaNegocioException(
                f"No es posible validar: faltan resultados capturados para los estudios: {', '.join(faltantes)}.",
                409,
            )
        if orden.estado != EstadoOrden.RESULTADOS_CAPTURADOS:
            raise ReglaNegocioException(
                f"Transición de estado inválida: no se puede pasar de '{orden.estado.value}' a 'VALIDADO'.",
                409,
            )

        for res in orden.resultados.values():
            res.validar_formalmente(usuario)

        orden.cambiar_estado(EstadoOrden.VALIDADO)
        return orden

    def liberar_resultados(self, folio: str, id_quimico: str) -> OrdenEstudio:
        usuario = self.obtener_usuario(id_quimico)
        if not isinstance(usuario, Quimico):
            raise ReglaNegocioException(
                "Solo un usuario con rol QUIMICO puede ejecutar operaciones de laboratorio.",
                403,
            )
        orden = self.obtener_orden(folio)
        if (
            orden.estado != EstadoOrden.VALIDADO
            or not orden.todos_resultados_validados()
        ):
            raise ReglaNegocioException(
                "BLOQUEO CLÍNICO: No se permite liberar resultados sin validación clínica formal de un químico.",
                409,
            )
        orden.cambiar_estado(EstadoOrden.LIBERADO)
        return orden


class LaboratorioController:
    def __init__(self, service: LaboratorioService) -> None:
        self._service = service

    def get_personal(self) -> List[dict]:
        return [u.to_dict() for u in self._service.listar_personal()]

    def get_ordenes(self) -> List[dict]:
        return [o.to_dict() for o in self._service.listar_ordenes()]

    def post_pago(self, payload: dict) -> dict:
        orden = self._service.confirmar_pago(
            folio=payload.get("folio", ""),
            id_usuario=payload.get("id_usuario", ""),
        )
        return {
            "mensaje": f"Pago confirmado correctamente. Folio: {orden.folio} | Nuevo estado: {orden.estado.value}",
            "orden": orden.to_dict(),
        }

    def post_muestra(self, payload: dict) -> dict:
        muestra = self._service.registrar_muestra(
            folio=payload.get("folio", ""),
            tipo_muestra=payload.get("tipo_muestra", ""),
            id_recepcionista=payload.get("id_usuario", ""),
            observaciones=payload.get("observaciones", ""),
        )
        orden = self._service.obtener_orden(muestra.folio_orden)
        return {
            "mensaje": f"Muestra registrada correctamente. Código: {muestra.codigo_muestra} | Orden: {orden.folio} | Estado: {orden.estado.value}",
            "muestra": muestra.to_dict(),
            "orden": orden.to_dict(),
        }

    def post_procesar(self, payload: dict) -> dict:
        orden = self._service.iniciar_procesamiento(
            folio=payload.get("folio", ""),
            id_quimico=payload.get("id_usuario", ""),
        )
        return {
            "mensaje": f"Procesamiento iniciado en laboratorio. Folio: {orden.folio} | Estado: {orden.estado.value}",
            "orden": orden.to_dict(),
        }

    def post_resultados(self, payload: dict) -> dict:
        cod = payload.get("codigo_estudio", "").strip().upper()
        orden = self._service.capturar_resultado(
            folio=payload.get("folio", ""),
            id_quimico=payload.get("id_usuario", ""),
            codigo_estudio=cod,
            parametro=payload.get("parametro", ""),
            valor_medido=payload.get("valor_medido", ""),
            unidad=payload.get("unidad", ""),
            rango_referencia=payload.get("rango_referencia", ""),
            fuera_de_rango=bool(payload.get("fuera_de_rango", False)),
            observaciones_clinicas=payload.get("observaciones_clinicas", ""),
        )
        return {
            "mensaje": f"Resultados capturados para estudio {cod} (validado = False). Estado de orden: {orden.estado.value}",
            "orden": orden.to_dict(),
        }

    def post_validar(self, payload: dict) -> dict:
        id_quimico = payload.get("id_usuario", "")
        orden = self._service.validar_resultados(
            folio=payload.get("folio", ""),
            id_quimico=id_quimico,
        )
        quimico = self._service.obtener_usuario(id_quimico)
        cedula = getattr(quimico, "cedula_profesional", "")
        return {
            "mensaje": f"Validación clínica formal completada por {quimico.nombre} (Céd. {cedula}). Estado: {orden.estado.value}",
            "orden": orden.to_dict(),
        }

    def post_liberar(self, payload: dict) -> dict:
        orden = self._service.liberar_resultados(
            folio=payload.get("folio", ""),
            id_quimico=payload.get("id_usuario", ""),
        )
        return {
            "mensaje": f"Resultados liberados y disponibles para el paciente. Folio: {orden.folio} | Estado: {orden.estado.value}",
            "orden": orden.to_dict(),
        }


# ==============================================================================
# 4. PRUEBAS UNITARIAS Y DE INTEGRACIÓN (REGLAS DE NEGOCIO ETAPA 2)
# ==============================================================================
class TestEtapa2Laboratorio(unittest.TestCase):
    def setUp(self) -> None:
        self.service = LaboratorioService()
        self.recep = Recepcionista(
            "REC-01", "Laura Méndez", "laura@labnorte.mx", "MATUTINO", "NORTE"
        )
        self.quimico = Quimico(
            "QUI-01",
            "QFB. Carlos Ruiz",
            "cruiz@labnorte.mx",
            cedula_profesional="9876543",
        )
        self.service.registrar_personal(self.recep)
        self.service.registrar_personal(self.quimico)

        self.orden_pagada = OrdenEstudio(
            folio="CLN-NORTE-2026-0001",
            nombre_paciente="Ana Sofía Morales Díaz",
            sucursal="Sucursal Norte",
            estudios={"BH-01": "Biometría Hemática Completa"},
            pagada=True,
        )
        self.orden_sin_pago = OrdenEstudio(
            folio="CLN-CENTRO-2026-0002",
            nombre_paciente="Luis Fernando Pérez Gómez",
            sucursal="Sucursal Centro",
            estudios={"QS-06": "Química Sanguínea de 6 Elementos"},
            pagada=False,
        )
        self.service.registrar_orden(self.orden_pagada)
        self.service.registrar_orden(self.orden_sin_pago)

    def test_flujo_valido_completo_hasta_liberacion(self) -> None:
        # 1. Recepción física de muestra
        muestra = self.service.registrar_muestra(
            "CLN-NORTE-2026-0001", "Sangre Venosa", "REC-01", "Ayuno verificado"
        )
        self.assertEqual(muestra.codigo_muestra, "MUE-CLN-NORTE-2026-0001-01")
        self.assertEqual(self.orden_pagada.estado, EstadoOrden.MUESTRA_TOMADA)

        # 2. Procesamiento y captura de resultado (inicia sin validar)
        self.service.iniciar_procesamiento("CLN-NORTE-2026-0001", "QUI-01")
        self.assertEqual(self.orden_pagada.estado, EstadoOrden.EN_PROCESO)

        self.service.capturar_resultado(
            "CLN-NORTE-2026-0001",
            "QUI-01",
            "BH-01",
            "Hemoglobina",
            "14.5",
            "g/dL",
            "13.0 - 17.0",
        )
        self.assertEqual(self.orden_pagada.estado, EstadoOrden.RESULTADOS_CAPTURADOS)
        self.assertFalse(self.orden_pagada.resultados["BH-01"].validado)

        # 3. Validación formal por químico y posterior liberación
        self.service.validar_resultados("CLN-NORTE-2026-0001", "QUI-01")
        self.assertEqual(self.orden_pagada.estado, EstadoOrden.VALIDADO)
        self.assertTrue(self.orden_pagada.resultados["BH-01"].validado)

        self.service.liberar_resultados("CLN-NORTE-2026-0001", "QUI-01")
        self.assertEqual(self.orden_pagada.estado, EstadoOrden.LIBERADO)

    def test_rechazo_liberar_resultados_sin_validar(self) -> None:
        self.service.registrar_muestra(
            "CLN-NORTE-2026-0001", "Sangre Venosa", "REC-01"
        )
        self.service.iniciar_procesamiento("CLN-NORTE-2026-0001", "QUI-01")
        self.service.capturar_resultado(
            "CLN-NORTE-2026-0001",
            "QUI-01",
            "BH-01",
            "Hemoglobina",
            "14.5",
            "g/dL",
            "13.0 - 17.0",
        )

        # Regla crítica: intentar liberar sin validación clínica debe ser rechazado
        with self.assertRaises(ReglaNegocioException) as ctx:
            self.service.liberar_resultados("CLN-NORTE-2026-0001", "QUI-01")
        self.assertIn("BLOQUEO CLÍNICO", ctx.exception.mensaje)
        self.assertEqual(self.orden_pagada.estado, EstadoOrden.RESULTADOS_CAPTURADOS)

    def test_rechazo_recepcion_muestra_orden_sin_pago(self) -> None:
        with self.assertRaises(ReglaNegocioException) as ctx:
            self.service.registrar_muestra(
                "CLN-CENTRO-2026-0002", "Suero Sanguíneo", "REC-01"
            )
        self.assertIn("Transición de estado inválida", ctx.exception.mensaje)
        self.assertEqual(self.orden_sin_pago.estado, EstadoOrden.PENDIENTE_PAGO)

    def test_rechazo_validacion_por_rol_no_quimico(self) -> None:
        self.service.registrar_muestra(
            "CLN-NORTE-2026-0001", "Sangre Venosa", "REC-01"
        )
        self.service.iniciar_procesamiento("CLN-NORTE-2026-0001", "QUI-01")
        self.service.capturar_resultado(
            "CLN-NORTE-2026-0001",
            "QUI-01",
            "BH-01",
            "Leucocitos",
            "6.8",
            "10^3/uL",
            "4.5 - 11.0",
        )
        with self.assertRaises(ReglaNegocioException) as ctx:
            self.service.validar_resultados("CLN-NORTE-2026-0001", "REC-01")
        self.assertEqual(ctx.exception.codigo_http, 403)


def crear_servicio_inicial() -> LaboratorioService:
    srv = LaboratorioService()
    srv.registrar_personal(
        Recepcionista(
            "REC-01",
            "Laura Méndez (Recepcionista)",
            "laura@labnorte.mx",
            "MATUTINO",
            "NORTE",
        )
    )
    srv.registrar_personal(
        Quimico(
            "QUI-01",
            "QFB. Carlos Ruiz (Químico Clínico)",
            "cruiz@labnorte.mx",
            cedula_profesional="9876543",
        )
    )
    srv.registrar_orden(
        OrdenEstudio(
            folio="CLN-NORTE-2026-0001",
            nombre_paciente="Ana Sofía Morales Díaz",
            sucursal="Sucursal Norte (Blvd. V. Carranza)",
            estudios={"BH-01": "Biometría Hemática Completa"},
            pagada=True,
        )
    )
    srv.registrar_orden(
        OrdenEstudio(
            folio="CLN-CENTRO-2026-0002",
            nombre_paciente="Luis Fernando Pérez Gómez",
            sucursal="Sucursal Centro (Allende)",
            estudios={"QS-06": "Química Sanguínea de 6 Elementos"},
            pagada=False,
        )
    )
    return srv


SERVICE = crear_servicio_inicial()
CONTROLLER = LaboratorioController(SERVICE)


# ==============================================================================
# 5. INTERFAZ WEB INTEGRADA Y SERVIDOR HTTP (ETAPA 2)
# ==============================================================================
HTML_ETAPA_2 = """<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Clínica Lab Norte — Etapa 2</title>
<style>
  body { font-family: 'Segoe UI', Arial, sans-serif; margin: 0; background: #f1f5f9; color: #1e293b; }
  header { background: #0f3d68; color: #fff; padding: 18px 32px; display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; }
  header h1 { margin: 0; font-size: 20px; }
  header p { margin: 4px 0 0; font-size: 13px; color: #cbd5e1; }
  .turno-box { background: rgba(255,255,255,0.12); padding: 8px 12px; border-radius: 6px; }
  .turno-box label { margin: 0 0 4px; color: #e2e8f0; font-size: 12px; }
  main { max-width: 1180px; margin: 22px auto; padding: 0 16px; display: grid; gap: 20px; }
  .grid-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 20px; }
  @media (max-width: 900px) { .grid-2 { grid-template-columns: 1fr; } }
  .card { background: #fff; border-radius: 8px; padding: 20px; box-shadow: 0 2px 8px rgba(15,23,42,.06); }
  h2 { margin: 0 0 14px; color: #0f3d68; font-size: 17px; border-bottom: 2px solid #e2e8f0; padding-bottom: 8px; }
  label { display: block; font-weight: 600; font-size: 13px; margin: 10px 0 4px; }
  input, select { width: 100%; padding: 8px 10px; border: 1px solid #cbd5e1; border-radius: 5px; box-sizing: border-box; font-size: 13px; }
  button { background: #0f3d68; color: #fff; border: none; padding: 9px 13px; border-radius: 5px; cursor: pointer; font-weight: 600; font-size: 12px; }
  button:hover { background: #17528a; }
  button.btn-sec { background: #0d9488; }
  button.btn-sec:hover { background: #0f766e; }
  button.btn-warn { background: #d97706; }
  button.btn-warn:hover { background: #b45309; }
  button.btn-ok { background: #15803d; }
  button.btn-ok:hover { background: #166534; }
  .btn-group { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 14px; }
  table { width: 100%; border-collapse: collapse; margin-top: 12px; font-size: 13px; }
  th, td { border: 1px solid #e2e8f0; padding: 8px 10px; text-align: left; vertical-align: top; }
  th { background: #f8fafc; color: #334155; }
  .alerta { padding: 10px 12px; border-radius: 5px; margin-top: 12px; font-size: 13px; display: none; }
  .alerta.err { background: #fef2f2; color: #991b1b; border: 1px solid #fecaca; }
  .alerta.ok { background: #f0fdf4; color: #166534; border: 1px solid #bbf7d0; }
  .badge { padding: 3px 8px; border-radius: 12px; font-size: 11px; font-weight: 700; display: inline-block; background: #e0f2fe; color: #0369a1; }
  .badge-liberado { background: #dcfce7; color: #166534; }
  .badge-pend { background: #fef3c7; color: #92400e; }
  pre { background: #0f172a; color: #e2e8f0; padding: 12px; border-radius: 6px; font-size: 12px; overflow-x: auto; display: none; margin-top: 10px; }
</style>
</head>
<body>
<header>
  <div>
    <h1>CLÍNICA LAB NORTE — Etapa 2</h1>
    <p>Recepción de Muestra, Procesamiento en Laboratorio y Validación Clínica</p>
  </div>
  <div class="turno-box">
    <label for="selPersonal">Personal Interno en Turno</label>
    <select id="selPersonal"></select>
  </div>
</header>

<main>
  <div class="grid-2">
    <!-- MÓDULO CU-03 -->
    <section class="card">
      <h2>1. Recepción Física de Muestra (CU-03)</h2>
      <label>Folio de Orden *</label>
      <input id="recFolio" value="CLN-NORTE-2026-0001" placeholder="Ej. CLN-NORTE-2026-0001">

      <label>Tipo de Muestra *</label>
      <select id="recTipoMuestra">
        <option value="Sangre Venosa (Tubo Lila EDTA)">Sangre Venosa (Tubo Lila EDTA)</option>
        <option value="Suero Sanguíneo (Tubo Rojo/Amarillo)">Suero Sanguíneo (Tubo Rojo/Amarillo)</option>
        <option value="Orina Recolectada (Frasco Estéril)">Orina Recolectada (Frasco Estéril)</option>
      </select>

      <label>Observaciones de Recepción</label>
      <input id="recObs" placeholder="Ej. Paciente cumplió horas de ayuno requeridas">

      <div class="btn-group">
        <button class="btn-warn" onclick="confirmarPago()">Confirmar Pago en Caja</button>
        <button onclick="registrarMuestra()">Confirmar Llegada y Registrar Muestra</button>
      </div>
      <div id="msgMuestra" class="alerta"></div>
    </section>

    <!-- MÓDULO CU-04 -->
    <section class="card">
      <h2>2. Procesamiento, Captura y Validación Clínica (CU-04)</h2>
      <div style="display:grid; grid-template-columns:1fr 1fr; gap:10px;">
        <div>
          <label>Folio de Orden en Laboratorio *</label>
          <input id="labFolio" value="CLN-NORTE-2026-0001">
        </div>
        <div>
          <label>Código de Estudio *</label>
          <input id="labCodigoEstudio" value="BH-01">
        </div>
      </div>

      <label>Parámetro Evaluado *</label>
      <input id="labParametro" value="Hemoglobina">

      <div style="display:grid; grid-template-columns:1fr 1fr 1fr; gap:8px;">
        <div>
          <label>Valor Medido *</label>
          <input id="labValor" value="14.5">
        </div>
        <div>
          <label>Unidad *</label>
          <input id="labUnidad" value="g/dL">
        </div>
        <div>
          <label>Rango de Referencia *</label>
          <input id="labRango" value="13.0 - 17.0">
        </div>
      </div>

      <label style="display:flex; align-items:center; gap:8px; margin-top:10px;">
        <input id="labFueraRango" type="checkbox" style="width:auto;">
        Resultado fuera de rango de referencia
      </label>

      <label>Observaciones Clínicas</label>
      <input id="labObs" placeholder="Ej. Muestra íntegra, lectura verificada">

      <div class="btn-group">
        <button onclick="iniciarProcesamiento()">1. Iniciar Procesamiento</button>
        <button class="btn-sec" onclick="capturarResultado()">2. Guardar Resultados</button>
        <button class="btn-warn" onclick="validarResultados()">3. Validar Clínicamente</button>
        <button class="btn-ok" onclick="liberarResultados()">4. Liberar para Paciente</button>
      </div>
      <div id="msgLab" class="alerta"></div>
    </section>
  </div>

  <!-- TABLERO DE CONTROL Y PRUEBAS UNITARIAS -->
  <section class="card">
    <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px;">
      <h2 style="margin:0; border:none;">3. Tablero de Control de Estados, Muestras y Resultados (Etapa 2)</h2>
      <button class="btn-sec" onclick="ejecutarPruebasUnitarias()">Ejecutar Pruebas Unitarias (Reglas de Negocio)</button>
    </div>
    <table>
      <thead>
        <tr>
          <th>Folio Orden</th>
          <th>Paciente</th>
          <th>Estudios</th>
          <th>Código Muestra</th>
          <th>Estado Actual</th>
          <th>Validación Clínica</th>
          <th>Detalle de Resultados</th>
          <th>Acción</th>
        </tr>
      </thead>
      <tbody id="tbodyOrdenes"></tbody>
    </table>
    <pre id="consolaPruebas"></pre>
  </section>
</main>

<script>
async function postAPI(url, payload, alertaId) {
  const box = document.getElementById(alertaId);
  box.style.display = 'none';
  payload.id_usuario = document.getElementById('selPersonal').value;

  const res = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload)
  });
  const data = await res.json();

  box.style.display = 'block';
  if (!res.ok) {
    box.className = 'alerta err';
    box.innerText = data.error;
    return;
  }
  box.className = 'alerta ok';
  box.innerText = data.mensaje;
  cargarOrdenes();
}

async function cargarPersonal() {
  const res = await fetch('/api/personal');
  const lista = await res.json();
  document.getElementById('selPersonal').innerHTML = lista.map(u =>
    `<option value="${u.id_usuario}">${u.id_usuario} - ${u.nombre} [${u.rol}]</option>`
  ).join('');
}

function confirmarPago() {
  postAPI('/api/ordenes/pago', { folio: document.getElementById('recFolio').value }, 'msgMuestra');
}

function registrarMuestra() {
  postAPI('/api/ordenes/muestra', {
    folio: document.getElementById('recFolio').value,
    tipo_muestra: document.getElementById('recTipoMuestra').value,
    observaciones: document.getElementById('recObs').value
  }, 'msgMuestra');
}

function iniciarProcesamiento() {
  postAPI('/api/ordenes/procesar', { folio: document.getElementById('labFolio').value }, 'msgLab');
}

function capturarResultado() {
  postAPI('/api/ordenes/resultados', {
    folio: document.getElementById('labFolio').value,
    codigo_estudio: document.getElementById('labCodigoEstudio').value,
    parametro: document.getElementById('labParametro').value,
    valor_medido: document.getElementById('labValor').value,
    unidad: document.getElementById('labUnidad').value,
    rango_referencia: document.getElementById('labRango').value,
    fuera_de_rango: document.getElementById('labFueraRango').checked,
    observaciones_clinicas: document.getElementById('labObs').value
  }, 'msgLab');
}

function validarResultados() {
  postAPI('/api/ordenes/validar', { folio: document.getElementById('labFolio').value }, 'msgLab');
}

function liberarResultados() {
  postAPI('/api/ordenes/liberar', { folio: document.getElementById('labFolio').value }, 'msgLab');
}

function seleccionarFolio(folio, codEstudio) {
  document.getElementById('recFolio').value = folio;
  document.getElementById('labFolio').value = folio;
  document.getElementById('labCodigoEstudio').value = codEstudio;
}

async function cargarOrdenes() {
  const res = await fetch('/api/ordenes');
  const ordenes = await res.json();
  document.getElementById('tbodyOrdenes').innerHTML = ordenes.map(o => {
    const cods = Object.keys(o.estudios);
    const detallesTxt = Object.values(o.resultados).map(r =>
      `<b>${r.codigo_estudio}</b> (${r.validado ? 'Validado' : 'Sin validar'}): ` +
      r.detalles.map(d => `${d.parametro}=${d.valor_medido} ${d.unidad}`).join(', ')
    ).join('<br>') || 'Sin resultados';

    let badgeClass = 'badge';
    if (o.estado === 'LIBERADO') badgeClass += ' badge-liberado';
    if (o.estado === 'PENDIENTE_PAGO') badgeClass += ' badge-pend';

    return `
      <tr>
        <td><b>${o.folio}</b></td>
        <td>${o.nombre_paciente}</td>
        <td>${cods.map(c => `${c} - ${o.estudios[c]}`).join('<br>')}</td>
        <td>${o.muestra ? o.muestra.codigo_muestra : 'Pendiente'}</td>
        <td><span class="${badgeClass}">${o.estado}</span></td>
        <td>${o.todos_validados ? 'Validado formalmente' : 'No validado'}</td>
        <td>${detallesTxt}</td>
        <td><button onclick="seleccionarFolio('${o.folio}', '${cods[0] || ''}')">Seleccionar</button></td>
      </tr>
    `;
  }).join('');
}

async function ejecutarPruebasUnitarias() {
  const consola = document.getElementById('consolaPruebas');
  consola.style.display = 'block';
  consola.innerText = 'Ejecutando suite unittest...';
  const res = await fetch('/api/pruebas', { method: 'POST' });
  const data = await res.json();
  consola.innerText = data.salida;
}

cargarPersonal();
cargarOrdenes();
</script>
</body>
</html>
"""


class Etapa2HTTPHandler(BaseHTTPRequestHandler):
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
            html = HTML_ETAPA_2.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)
        elif parsed.path == "/api/personal":
            self._enviar_json(200, CONTROLLER.get_personal())
        elif parsed.path == "/api/ordenes":
            self._enviar_json(200, CONTROLLER.get_ordenes())
        else:
            self._enviar_json(404, {"error": "Endpoint no encontrado."})

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        try:
            if parsed.path == "/api/ordenes/pago":
                self._enviar_json(200, CONTROLLER.post_pago(self._leer_json()))
            elif parsed.path == "/api/ordenes/muestra":
                self._enviar_json(200, CONTROLLER.post_muestra(self._leer_json()))
            elif parsed.path == "/api/ordenes/procesar":
                self._enviar_json(200, CONTROLLER.post_procesar(self._leer_json()))
            elif parsed.path == "/api/ordenes/resultados":
                self._enviar_json(200, CONTROLLER.post_resultados(self._leer_json()))
            elif parsed.path == "/api/ordenes/validar":
                self._enviar_json(200, CONTROLLER.post_validar(self._leer_json()))
            elif parsed.path == "/api/ordenes/liberar":
                self._enviar_json(200, CONTROLLER.post_liberar(self._leer_json()))
            elif parsed.path == "/api/pruebas":
                buffer = io.StringIO()
                suite = unittest.defaultTestLoader.loadTestsFromTestCase(
                    TestEtapa2Laboratorio
                )
                runner = unittest.TextTestRunner(stream=buffer, verbosity=2)
                resultado = runner.run(suite)
                self._enviar_json(
                    200,
                    {
                        "exitoso": resultado.wasSuccessful(),
                        "salida": buffer.getvalue(),
                    },
                )
            else:
                self._enviar_json(404, {"error": "Endpoint no encontrado."})
        except ReglaNegocioException as ex:
            self._enviar_json(ex.codigo_http, {"error": ex.mensaje})


if __name__ == "__main__":
    if "--test" in sys.argv:
        sys.argv.remove("--test")
        unittest.main(verbosity=2)
    else:
        puerto = int(os.environ.get("PORT", 8080))
        servidor = HTTPServer(("0.0.0.0", puerto), Etapa2HTTPHandler)
        print(f"Clínica Lab Norte (Etapa 2) ejecutándose en http://127.0.0.1:{puerto}")
        servidor.serve_forever()