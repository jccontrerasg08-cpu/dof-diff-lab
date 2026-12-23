from __future__ import annotations

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dof_diff_lab.monitor import RULE_VERSION, derive_tags

# Títulos reales del DOF (2026) y el tema que deben llevar.
CASES = {
    "Resolución final de la investigación antidumping sobre las importaciones de vajillas": "trade",
    "Decreto por el que se reforman y adicionan diversas disposiciones de la Ley Aduanera.": "trade",
    "Tasas de interés interbancarias de equilibrio.": "financial",
    "Tipo de cambio para solventar obligaciones denominadas en moneda extranjera": "financial",
    "Acuerdo por el cual se dan a conocer los montos de los estímulos fiscales aplicables a la enajenación de gasolinas": "fiscal",
    "Sentencia dictada por el Tribunal Pleno de la Suprema Corte de Justicia de la Nación": "judicial",
    "Acuerdo del Consejo General del Instituto Nacional Electoral por el que se aprueba": "electoral",
    "Decreto por el que se expropia por causa de utilidad pública la superficie del ejido": "land",
    "Convenio de Coordinación que celebran la Secretaría de Salud y el Estado de Sonora": "intergovernmental",
    "Norma Oficial Mexicana NOM-059-SEMARNAT-2026, Protección Ambiental": "standards",
    "Aviso por el que se da a conocer el Código de Conducta de la Administración del Sistema Portuario Nacional": "public_integrity",
    "Aviso por el que se da a conocer el extracto de la solicitud de registro constitutivo como asociación religiosa": "religious_affairs",
    "Acuerdo por el que se modifica la Delimitación del Recinto Portuario del Puerto de Guaymas": "transport",
    "Acuerdo por el que se señalan los días inhábiles para el Centro de Investigación": "administrative_calendar",
    "Aviso por el que se publica la información contenida en la solicitud de reconocimiento de la denominación de origen protegida en el extranjero": "intellectual_property",
    "Cancelación del Exequátur número veintiuno, expedido a favor del señor Cónsul Honorario": "foreign_affairs",
    "Aviso mediante el cual se informa de la publicación del Manual General de Organización de AGROASEMEX, S.A.": "administrative_organization",
    "Costo porcentual promedio de captación de los pasivos en moneda nacional a cargo de las instituciones de banca múltiple del país (CPP).": "financial",
    "Acuerdo por el que se establecen acciones de simplificación para trámites que se realizan ante la Secretaría de Infraestructura, Comunicaciones y Transportes": "transport",
}

# Falsos positivos que ya se corrigieron.
NOT = {
    "Convenio de Coordinación que celebran la Secretaría de Desarrollo Agrario, Territorial y Urbano": "land",
    "Circular por la que se comunica a la Fiscalía General de la República": "fiscal",
}


def topics(title: str) -> set[str]:
    return {t["value"] for t in derive_tags(title) if t["name"] == "topic"}


ROUTINE = (
    "Tipo de cambio para solventar obligaciones denominadas en moneda extranjera pagaderas en la República Mexicana.",
    "Tasas de interés interbancarias de equilibrio.",
    "Tasa de interés interbancaria de equilibrio de fondeo a un día hábil bancario.",
    "Índice nacional de precios al consumidor.",
    "Valor de la unidad de inversión.",
    "Acuerdo por el cual se dan a conocer los montos de los estímulos fiscales aplicables a la enajenación de gasolinas en la región fronteriza",
)
NOT_ROUTINE = (
    "Decreto por el que se modifica la Tarifa de la Ley de los Impuestos Generales de Importación y de Exportación.",
    "Acuerdo por el que se modifica el tipo de cambio de referencia del programa",
)


def topics_with(title: str, issuer: str) -> set[str]:
    return {t["value"] for t in derive_tags(title, issuer) if t["name"] == "topic"}


def signals(title: str) -> set[str]:
    return {t["value"] for t in derive_tags(title) if t["name"] == "signal"}


def main() -> None:
    assert RULE_VERSION == "1.5"
    for title, topic in CASES.items():
        assert topic in topics(title), (title, topics(title))
    assert "correction" in signals("Nota Aclaratoria al Convenio de Coordinación para el otorgamiento del subsidio")
    assert "correction" in signals("Fe de erratas al Acuerdo publicado el 3 de diciembre de 2026")
    assert "public_consultation" in signals("Aviso de consulta pública del Proyecto de Norma Oficial Mexicana PROY-NOM-086-SE-2026")
    assert not signals("Convenio de Coordinación que celebran la Secretaría de Salud y el Estado de Sonora") & {"correction", "public_consultation"}
    # Respaldo por emisor: solo si el título no da tema, y con confianza baja.
    fallback = [t for t in derive_tags("Acuerdo por el que se deja sin efectos el Criterio No. 6/2015", "SECRETARIA DE HACIENDA Y CREDITO PUBLICO") if t["name"] == "topic"]
    assert [(t["value"], t["confidence"], t["rule_id"]) for t in fallback] == [("fiscal", "low", "topic.issuer.fiscal")], fallback
    assert topics("Acuerdo por el que se deja sin efectos el Criterio No. 6/2015") == {"other"}
    assert topics_with("Tipo de cambio para solventar obligaciones", "SECRETARIA DE HACIENDA Y CREDITO PUBLICO") == {"financial"}
    assert "trade" in topics("Acuerdo que modifica al diverso por el que se dan a conocer los Números de Identificación Comercial (NICO)")
    for title in ROUTINE:
        assert "routine_publication" in signals(title), title
    for title in NOT_ROUTINE:
        assert "routine_publication" not in signals(title), title
    for title, topic in NOT.items():
        assert topic not in topics(title), (title, topics(title))


if __name__ == "__main__":
    main()
