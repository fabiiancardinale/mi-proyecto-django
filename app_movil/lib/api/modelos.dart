/// Modelos de lo que devuelve la API de Django (/api/panel/, /api/clientes/).
library;

double? _d(Object? v) => v == null ? null : (v as num).toDouble();
DateTime? _f(Object? v) => v == null ? null : DateTime.tryParse(v as String);

class Usuario {
  Usuario({
    required this.id,
    required this.username,
    required this.nombre,
    required this.email,
    required this.role,
    required this.esAdmin,
  });

  final int id;
  final String username;
  final String nombre;
  final String email;
  final String role;

  /// Rol administrador o superusuario: ve la parte de administración.
  final bool esAdmin;

  factory Usuario.desdeJson(Map<String, dynamic> j) => Usuario(
        id: j['id'] as int,
        username: j['username'] as String,
        nombre: (j['nombre'] ?? j['username']) as String,
        email: (j['email'] ?? '') as String,
        role: (j['role'] ?? 'user') as String,
        esAdmin: (j['es_admin'] ?? j['role'] == 'admin') as bool,
      );
}

class Perfil {
  Perfil({
    required this.ubicacion,
    required this.idExterno,
    required this.encargado,
    required this.telefono,
    required this.direccion,
    required this.link,
    required this.ultimaMantencion,
    required this.proximaMantencion,
    required this.diasParaMantencion,
    required this.intervaloMeses,
    this.fechaPuestaMarcha,
  });

  final String ubicacion;
  final String idExterno;
  final String encargado;
  final String telefono;
  final String direccion;
  final String link;
  final DateTime? ultimaMantencion;
  final DateTime? proximaMantencion;
  final int? diasParaMantencion;
  final int intervaloMeses;

  /// Puesta en marcha de la caldera: separa el "antes" del "después".
  final DateTime? fechaPuestaMarcha;

  bool get tieneLink => link.startsWith('http://') || link.startsWith('https://');

  factory Perfil.desdeJson(Map<String, dynamic> j) => Perfil(
        ubicacion: (j['location'] ?? '') as String,
        idExterno: (j['external_id'] ?? '') as String,
        encargado: (j['manager_name'] ?? '') as String,
        telefono: (j['phone'] ?? '') as String,
        direccion: (j['address'] ?? '') as String,
        link: (j['link'] ?? '') as String,
        ultimaMantencion: _f(j['last_maintenance']),
        proximaMantencion: _f(j['next_maintenance']),
        diasParaMantencion: j['days_to_next_maintenance'] as int?,
        intervaloMeses: (j['maintenance_interval_months'] ?? 12) as int,
        fechaPuestaMarcha: _f(j['fecha_puesta_marcha']),
      );
}

class Resumen {
  Resumen({this.totalAgua, this.totalGas, this.totalCosto, this.promedioAgua, this.promedioGas});

  final double? totalAgua;
  final double? totalGas;
  final double? totalCosto;
  final double? promedioAgua;
  final double? promedioGas;

  factory Resumen.desdeJson(Map<String, dynamic> j) => Resumen(
        totalAgua: _d(j['total_water']),
        totalGas: _d(j['total_gas']),
        totalCosto: _d(j['total_cost']),
        promedioAgua: _d(j['water_avg']),
        promedioGas: _d(j['gas_avg']),
      );
}

/// Doce posiciones (enero a diciembre). null = mes sin registro.
class Serie {
  Serie(this.agua, this.gas, [List<double?>? costo]) : costo = costo ?? List.filled(12, null);

  final List<double?> agua;
  final List<double?> gas;
  final List<double?> costo;

  factory Serie.desdeJson(Map<String, dynamic> j) => Serie(
        (j['water'] as List).map(_d).toList(),
        (j['gas'] as List).map(_d).toList(),
        (j['cost'] as List?)?.map(_d).toList(),
      );
}

class FilaHistorial {
  FilaHistorial({
    required this.anio,
    required this.mes,
    required this.nombreMes,
    this.agua,
    this.gas,
    this.costo,
    this.pctAgua,
    this.pctGas,
    this.boleta = '',
    this.desde,
    this.hasta,
    this.id,
    this.boletas = const [],
  });

  final int anio;
  final String mes;
  final String nombreMes;
  final double? agua;
  final double? gas;
  final double? costo;
  final double? pctAgua;
  final double? pctGas;
  final String boleta;
  final DateTime? desde;
  final DateTime? hasta;
  final int? id;
  final List<int> boletas;

  bool get tieneBoleta => boletas.isNotEmpty;

  factory FilaHistorial.desdeJson(Map<String, dynamic> j) => FilaHistorial(
        anio: j['year'] as int,
        mes: j['month'] as String,
        nombreMes: j['month_label'] as String,
        agua: _d(j['m3_water']),
        gas: _d(j['m3_gas']),
        costo: _d(j['cost']),
        pctAgua: _d(j['pct_water']),
        pctGas: _d(j['pct_gas']),
        boleta: (j['boleta_numero'] as String?) ?? '',
        desde: _f(j['periodo_desde']),
        hasta: _f(j['periodo_hasta']),
        id: j['id'] as int?,
        boletas: ((j['boletas'] ?? const []) as List).cast<int>(),
      );
}

class Panel {
  Panel({
    required this.usuario,
    required this.perfil,
    required this.anio,
    required this.resumen,
    required this.series,
    required this.historial,
    this.antesDespues,
    this.lectorActivo = false,
  });

  final Usuario usuario;
  final Perfil? perfil;
  final int? anio;
  final Resumen resumen;
  final Map<int, Serie> series;
  final List<FilaHistorial> historial;
  final AntesDespues? antesDespues;

  /// El servidor tiene configurada la lectura de boletas con IA.
  final bool lectorActivo;

  /// Años con datos, del más reciente al más antiguo.
  List<int> get anios => series.keys.toList()..sort((a, b) => b.compareTo(a));

  factory Panel.desdeJson(Map<String, dynamic> j) => Panel(
        usuario: Usuario.desdeJson(j['usuario'] as Map<String, dynamic>),
        perfil: j['perfil'] == null ? null : Perfil.desdeJson(j['perfil'] as Map<String, dynamic>),
        anio: j['anio'] as int?,
        resumen: Resumen.desdeJson(j['resumen'] as Map<String, dynamic>),
        series: (j['series'] as Map<String, dynamic>).map(
          (anio, s) => MapEntry(int.parse(anio), Serie.desdeJson(s as Map<String, dynamic>)),
        ),
        historial: (j['historial'] as List)
            .map((f) => FilaHistorial.desdeJson(f as Map<String, dynamic>))
            .toList(),
        antesDespues: j['antes_despues'] == null
            ? null
            : AntesDespues.desdeJson(j['antes_despues'] as Map<String, dynamic>),
        lectorActivo: (j['lector_activo'] ?? false) as bool,
      );
}

/// Cuenta y perfil de un cliente, como los ve el administrador.
class FichaCliente {
  FichaCliente({
    required this.id,
    required this.username,
    required this.email,
    required this.role,
    required this.esAdmin,
    required this.activo,
    required this.creado,
    required this.ultimoAcceso,
    required this.ubicacion,
    required this.idExterno,
    required this.encargado,
    required this.telefono,
    required this.direccion,
    required this.link,
    required this.ultimaMantencion,
    required this.proximaMantencion,
    required this.diasParaMantencion,
    required this.intervaloMeses,
    this.fechaPuestaMarcha,
    this.recordatoriosActivos = true,
  });

  final int id;
  final String username;
  final String email;
  final String role;
  final bool esAdmin;
  final bool activo;
  final DateTime? creado;
  final DateTime? ultimoAcceso;
  final String ubicacion;
  final String idExterno;
  final String encargado;
  final String telefono;
  final String direccion;
  final String link;
  final DateTime? ultimaMantencion;
  final DateTime? proximaMantencion;
  final int? diasParaMantencion;
  final int intervaloMeses;

  /// Puesta en marcha de la caldera: separa el "antes" del "después".
  final DateTime? fechaPuestaMarcha;
  final bool recordatoriosActivos;

  bool get tieneLink => link.isNotEmpty;

  factory FichaCliente.desdeJson(Map<String, dynamic> j) => FichaCliente(
        id: j['id'] as int,
        username: j['username'] as String,
        email: (j['email'] ?? '') as String,
        role: (j['role'] ?? 'user') as String,
        esAdmin: (j['es_admin'] ?? false) as bool,
        activo: (j['is_active'] ?? true) as bool,
        creado: _f(j['date_joined']),
        ultimoAcceso: _f(j['last_login']),
        ubicacion: (j['location'] ?? '') as String,
        idExterno: (j['external_id'] ?? '') as String,
        encargado: (j['manager_name'] ?? '') as String,
        telefono: (j['phone'] ?? '') as String,
        direccion: (j['address'] ?? '') as String,
        link: (j['link'] ?? '') as String,
        ultimaMantencion: _f(j['last_maintenance']),
        proximaMantencion: _f(j['next_maintenance']),
        diasParaMantencion: j['days_to_next_maintenance'] as int?,
        intervaloMeses: (j['maintenance_interval_months'] ?? 12) as int,
        fechaPuestaMarcha: _f(j['fecha_puesta_marcha']),
        recordatoriosActivos: (j['recordatorios_activos'] ?? true) as bool,
      );
}

class ConteoAdmin {
  ConteoAdmin({
    required this.total,
    required this.activos,
    required this.inactivos,
    required this.sinLink,
    required this.mantencionVencida,
    required this.mantencionProxima,
  });

  final int total;
  final int activos;
  final int inactivos;
  final int sinLink;
  final int mantencionVencida;
  final int mantencionProxima;

  factory ConteoAdmin.desdeJson(Map<String, dynamic> j) => ConteoAdmin(
        total: j['total'] as int,
        activos: j['activos'] as int,
        inactivos: j['inactivos'] as int,
        sinLink: j['sin_link'] as int,
        mantencionVencida: j['mantencion_vencida'] as int,
        mantencionProxima: j['mantencion_proxima'] as int,
      );
}

/// Pantalla de resumen del administrador.
class ResumenAdmin {
  ResumenAdmin({required this.conteo, required this.mantencion, required this.sinLink});

  final ConteoAdmin conteo;
  final List<FichaCliente> mantencion;
  final List<FichaCliente> sinLink;

  factory ResumenAdmin.desdeJson(Map<String, dynamic> j) => ResumenAdmin(
        conteo: ConteoAdmin.desdeJson(j['conteo'] as Map<String, dynamic>),
        mantencion: [for (final f in j['mantencion'] as List) FichaCliente.desdeJson(f as Map<String, dynamic>)],
        sinLink: [for (final f in j['sin_link'] as List) FichaCliente.desdeJson(f as Map<String, dynamic>)],
      );
}

/// Totales de una medida en los meses comparables (antes y después).
class MedidaAD {
  MedidaAD({required this.meses, required this.antes, required this.despues, this.variacion});

  final int meses;
  final double antes;
  final double despues;
  final double? variacion;

  factory MedidaAD.desdeJson(Map<String, dynamic> j) => MedidaAD(
        meses: j['meses'] as int,
        antes: _d(j['antes'])!,
        despues: _d(j['despues'])!,
        variacion: _d(j['variacion']),
      );
}

/// Un mes después de la puesta en marcha y el mismo mes de antes.
class ParAD {
  ParAD({required this.mes, required this.anioAntes, required this.anioDespues, required this.gas, required this.costo});

  final String mes;
  final int anioAntes;
  final int anioDespues;
  final (double?, double?) gas;
  final (double?, double?) costo;

  factory ParAD.desdeJson(Map<String, dynamic> j) {
    (double?, double?) par(Object? v) {
      final l = v as List;
      return (_d(l[0]), _d(l[1]));
    }

    return ParAD(
      mes: j['mes'] as String,
      anioAntes: j['anio_antes'] as int,
      anioDespues: j['anio_despues'] as int,
      gas: par(j['gas']),
      costo: par(j['costo']),
    );
  }
}

/// Comparativa antes/después de la puesta en marcha de la caldera.
/// [estado]: 'sin_fecha', 'sin_pares' u 'ok'.
class AntesDespues {
  AntesDespues({required this.estado, this.fecha, this.medidas = const {}, this.pares = const [], this.texto = const []});

  final String estado;
  final DateTime? fecha;
  final Map<String, MedidaAD> medidas;
  final List<ParAD> pares;
  final List<String> texto;

  factory AntesDespues.desdeJson(Map<String, dynamic> j) => AntesDespues(
        estado: j['estado'] as String,
        fecha: _f(j['fecha']),
        medidas: ((j['medidas'] ?? <String, dynamic>{}) as Map<String, dynamic>)
            .map((k, v) => MapEntry(k, MedidaAD.desdeJson(v as Map<String, dynamic>))),
        pares: ((j['pares'] ?? []) as List).map((p) => ParAD.desdeJson(p as Map<String, dynamic>)).toList(),
        texto: ((j['texto'] ?? []) as List).cast<String>(),
      );
}

/// Aviso que la app muestra como notificación del teléfono.
class Notificacion {
  Notificacion({required this.id, required this.tipo, required this.titulo, required this.cuerpo, this.usuarioId});

  /// Identifica el aviso: si ya se mostró uno con este id, no se repite.
  final String id;
  final String tipo;
  final String titulo;
  final String cuerpo;
  final int? usuarioId;

  factory Notificacion.desdeJson(Map<String, dynamic> j) => Notificacion(
        id: j['id'] as String,
        tipo: (j['tipo'] ?? '') as String,
        titulo: j['titulo'] as String,
        cuerpo: j['cuerpo'] as String,
        usuarioId: j['user_id'] as int?,
      );
}
