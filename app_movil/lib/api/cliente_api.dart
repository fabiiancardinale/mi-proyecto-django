import 'dart:async';
import 'dart:convert';

import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:http/http.dart' as http;

import 'modelos.dart';

/// Servidor por defecto. Se puede cambiar al compilar:
///   flutter run --dart-define=API_URL=http://10.0.2.2:8000
/// o desde la pantalla de inicio de sesión ("Servidor").
const servidorPorDefecto = String.fromEnvironment('API_URL', defaultValue: 'http://82.25.79.89');

/// Error que se puede mostrar tal cual al usuario.
class ErrorApi implements Exception {
  ErrorApi(this.mensaje, {this.errores = const {}, this.codigo});

  final String mensaje;
  final Map<String, List<String>> errores;
  final int? codigo;

  @override
  String toString() => mensaje;
}

/// La sesión expiró y no se pudo renovar: hay que volver a iniciar sesión.
class SesionExpirada extends ErrorApi {
  SesionExpirada() : super('Tu sesión expiró. Vuelve a iniciar sesión.', codigo: 401);
}

/// Cliente HTTP de la API de EMATEL con autenticación JWT.
///
/// Guarda los tokens en el almacenamiento seguro del dispositivo y renueva
/// el token de acceso automáticamente cuando caduca.
class ClienteApi {
  ClienteApi({FlutterSecureStorage? almacen, http.Client? cliente})
      : _almacen = almacen ?? const FlutterSecureStorage(),
        _http = cliente ?? http.Client();

  final FlutterSecureStorage _almacen;
  final http.Client _http;
  static const _tiempoMaximo = Duration(seconds: 20);

  /// Subir archivos y la lectura con IA de varias boletas pueden tardar más.
  static const _tiempoArchivos = Duration(seconds: 120);

  /// Fijo al compilar (API_URL). Los usuarios no lo pueden cambiar.
  String servidor = servidorPorDefecto;
  String? _access;
  String? _refresh;

  bool get tieneSesion => _refresh != null;

  /// Recupera los tokens guardados. Devuelve true si hay sesión.
  Future<bool> cargar() async {
    // Las versiones anteriores dejaban elegir el servidor en el login y lo
    // guardaban. Ahora es fijo: se ignora lo guardado y se borra.
    servidor = servidorPorDefecto;
    final guardado = await _almacen.read(key: 'servidor');
    if (guardado != null) {
      await _almacen.delete(key: 'servidor');
      if (_normalizar(guardado) != servidor) {
        // La sesión era de otro servidor: no sirve en este.
        await _almacen.delete(key: 'access');
        await _almacen.delete(key: 'refresh');
      }
    }
    _access = await _almacen.read(key: 'access');
    _refresh = await _almacen.read(key: 'refresh');
    return tieneSesion;
  }

  /// [servidor] solo existe para las pruebas; la app usa siempre el fijo.
  Future<void> iniciarSesion(String usuario, String clave, {String servidor = servidorPorDefecto}) async {
    this.servidor = _normalizar(servidor);
    final r = await _enviar(() => _http.post(
          _uri('/api/auth/token/'),
          headers: {'Content-Type': 'application/json'},
          body: jsonEncode({'username': usuario, 'password': clave}),
        ));
    if (r.statusCode == 401) {
      throw ErrorApi('Usuario o contraseña incorrectos.', codigo: 401);
    }
    final datos = _decodificar(r) as Map<String, dynamic>;
    _access = datos['access'] as String;
    _refresh = datos['refresh'] as String;
    await _almacen.write(key: 'access', value: _access);
    await _almacen.write(key: 'refresh', value: _refresh);
  }

  Future<void> cerrarSesion() async {
    _access = null;
    _refresh = null;
    await _almacen.delete(key: 'access');
    await _almacen.delete(key: 'refresh');
  }

  // ------------------------------------------------------------------ API

  Future<Panel> panel({int? usuarioId}) async {
    final datos = await _get('/api/panel/', {if (usuarioId != null) 'user_id': '$usuarioId'});
    return Panel.desdeJson(datos as Map<String, dynamic>);
  }

  /// Avisos de mantención para mostrar como notificación del teléfono.
  Future<List<Notificacion>> notificaciones() async {
    final datos = await _get('/api/notificaciones/') as Map<String, dynamic>;
    return [
      for (final n in datos['notificaciones'] as List) Notificacion.desdeJson(n as Map<String, dynamic>),
    ];
  }

  // ----------------------------------------------------- Administración

  Future<ResumenAdmin> resumenAdmin() async =>
      ResumenAdmin.desdeJson(await _get('/api/admin/resumen/') as Map<String, dynamic>);

  /// [estado]: 'activos' o 'inactivos'. [rol]: 'admin' o 'user'.
  Future<List<FichaCliente>> clientes({String busqueda = '', String? estado, String? rol}) async {
    final datos = await _get('/api/clientes/', {
      if (busqueda.isNotEmpty) 'q': busqueda,
      'status': ?estado,
      'role': ?rol,
    });
    return [for (final c in datos as List) FichaCliente.desdeJson(c as Map<String, dynamic>)];
  }

  Future<FichaCliente> crearCliente(Map<String, Object?> datos) async =>
      FichaCliente.desdeJson(await _post('/api/clientes/', datos) as Map<String, dynamic>);

  /// Solo se modifican los campos enviados.
  Future<FichaCliente> editarCliente(int id, Map<String, Object?> datos) async => FichaCliente.desdeJson(
        await _conToken((t) => _http.patch(_uri('/api/clientes/$id/'), headers: _cabeceras(t), body: jsonEncode(datos)))
            as Map<String, dynamic>,
      );

  Future<void> eliminarCliente(int id) =>
      _conToken((t) => _http.delete(_uri('/api/clientes/$id/'), headers: _cabeceras(t)));

  /// Registra o actualiza un mes. Solo se envían los campos con valor, así
  /// que completar el gas de un mes que ya tenía agua no borra el agua.
  ///
  /// [boleta] lleva los datos opcionales de la boleta con los nombres de la
  /// API (boleta_numero, fecha_emision, periodo_desde, gas_bruto, dias...).
  /// Devuelve si el mes se creó (o se actualizó) y su id, para adjuntarle la boleta.
  Future<({bool creado, int? id})> registrarConsumo({
    required int anio,
    required String mes,
    double? agua,
    double? gas,
    double? costo,
    int? dia,
    int? usuarioId,
    Map<String, Object?> boleta = const {},
  }) async {
    final datos = await _post('/api/consumption/', {
      'year': anio,
      'month': mes,
      'm3_water': ?agua,
      'm3_gas': ?gas,
      'cost': ?costo,
      'day': ?dia,
      'user_id': ?usuarioId,
      for (final MapEntry(:key, :value) in boleta.entries)
        if (value != null && value != '') key: value,
    });
    final r = datos as Map<String, dynamic>;
    return (creado: r['creado'] as bool, id: (r['registro'] as Map<String, dynamic>?)?['id'] as int?);
  }

  /// Sube un Excel. Sin [modo] devuelve la vista previa (no guarda nada);
  /// con [modo] ('solo_nuevos' o 'reemplazar') lo guarda.
  Future<Map<String, dynamic>> importarExcel({
    required List<int> bytes,
    required String nombre,
    String? modo,
    int? usuarioId,
  }) async {
    final datos = await _conToken((t) async {
      final pedido = http.MultipartRequest('POST', _uri('/api/consumption/importar/'))
        ..headers.addAll({'Authorization': 'Bearer $t', 'Accept': 'application/json'})
        ..files.add(http.MultipartFile.fromBytes('archivo', bytes, filename: nombre))
        ..fields.addAll({
          if (modo != null) 'confirmar': '1',
          'modo': ?modo,
          if (usuarioId != null) 'user_id': '$usuarioId',
        });
      return http.Response.fromStream(await _http.send(pedido));
    });
    return datos as Map<String, dynamic>;
  }

  // ------------------------------------------------------------ Boletas

  /// Envía archivos (multipart, campo `archivo` repetido) y campos extra.
  Future<Object?> _multipart(String ruta, List<({List<int> bytes, String nombre})> archivos,
          [Map<String, String> campos = const {}]) =>
      _conToken(tiempo: _tiempoArchivos, (t) async {
        final pedido = http.MultipartRequest('POST', _uri(ruta))
          ..headers.addAll({'Authorization': 'Bearer $t', 'Accept': 'application/json'})
          ..fields.addAll(campos)
          ..files.addAll([
            for (final a in archivos) http.MultipartFile.fromBytes('archivo', a.bytes, filename: a.nombre),
          ]);
        return http.Response.fromStream(await _http.send(pedido));
      });

  /// Agrega una o más boletas (PDF o fotos) a un mes.
  Future<List<int>> subirBoletas(int registroId, List<({List<int> bytes, String nombre})> archivos) async {
    final datos = await _multipart('/api/consumption/$registroId/boletas/', archivos) as Map<String, dynamic>;
    return (datos['boletas'] as List).cast<int>();
  }

  /// Enlace temporal (10 minutos) para abrir una boleta en el navegador.
  Future<Uri> enlaceBoleta(int boletaId) async {
    final datos = await _get('/api/boletas/$boletaId/') as Map<String, dynamic>;
    return Uri.parse(datos['url'] as String);
  }

  Future<void> quitarBoleta(int boletaId) =>
      _conToken((t) => _http.delete(_uri('/api/boletas/$boletaId/'), headers: _cabeceras(t)));

  /// La IA lee las boletas. No guarda nada: devuelve las filas para revisar.
  Future<Map<String, dynamic>> leerBoletas(List<({List<int> bytes, String nombre})> archivos, {int? usuarioId}) async =>
      await _multipart('/api/consumption/boletas/leer/', archivos, {
        if (usuarioId != null) 'user_id': '$usuarioId',
      }) as Map<String, dynamic>;

  /// Guarda las filas revisadas y adjunta los mismos archivos a su mes.
  Future<Map<String, dynamic>> guardarBoletas(
    List<({List<int> bytes, String nombre})> archivos,
    List<Map<String, dynamic>> filas, {
    required String modo,
    int? usuarioId,
  }) async =>
      await _multipart('/api/consumption/boletas/guardar/', archivos, {
        'filas': jsonEncode(filas),
        'modo': modo,
        if (usuarioId != null) 'user_id': '$usuarioId',
      }) as Map<String, dynamic>;

  /// Plantilla vacía para llenar (pública, se abre en el navegador).
  Uri get urlPlantilla => _uri('/panel/consumo/plantilla.xlsx');

  // ------------------------------------------------------------ Internos

  Future<Object?> _get(String ruta, [Map<String, String>? query]) =>
      _conToken((t) => _http.get(_uri(ruta, query), headers: _cabeceras(t)));

  Future<Object?> _post(String ruta, Map<String, Object?> cuerpo) => _conToken(
        (t) => _http.post(_uri(ruta), headers: _cabeceras(t), body: jsonEncode(cuerpo)),
      );

  /// Hace la petición y, si el token de acceso caducó, lo renueva y reintenta una vez.
  Future<Object?> _conToken(Future<http.Response> Function(String token) peticion, {Duration? tiempo}) async {
    if (_access == null) await _renovar();
    var r = await _enviar(() => peticion(_access!), tiempo: tiempo);
    if (r.statusCode == 401) {
      await _renovar();
      r = await _enviar(() => peticion(_access!), tiempo: tiempo);
    }
    if (r.statusCode == 401) throw SesionExpirada();
    return _decodificar(r);
  }

  Future<void> _renovar() async {
    if (_refresh == null) throw SesionExpirada();
    final r = await _enviar(() => _http.post(
          _uri('/api/auth/refresh/'),
          headers: {'Content-Type': 'application/json'},
          body: jsonEncode({'refresh': _refresh}),
        ));
    if (r.statusCode != 200) {
      await cerrarSesion();
      throw SesionExpirada();
    }
    final datos = jsonDecode(utf8.decode(r.bodyBytes)) as Map<String, dynamic>;
    _access = datos['access'] as String;
    await _almacen.write(key: 'access', value: _access);
    if (datos['refresh'] case final String nuevo) {
      _refresh = nuevo;
      await _almacen.write(key: 'refresh', value: nuevo);
    }
  }

  /// Envía la petición. Si la conexión se corta (por ejemplo, el servidor
  /// cerró una conexión que quedó abierta sin uso, o la red móvil se cayó un
  /// instante) se reintenta una vez antes de mostrar el error.
  Future<http.Response> _enviar(Future<http.Response> Function() peticion, {Duration? tiempo}) async {
    for (var intento = 1; ; intento++) {
      try {
        return await peticion().timeout(tiempo ?? _tiempoMaximo);
      } on TimeoutException {
        throw ErrorApi('El servidor no responde. Revisa tu conexión.');
      } on http.ClientException {
        if (intento < 2) {
          await Future<void>.delayed(const Duration(milliseconds: 300));
          continue;
        }
        throw ErrorApi('No se pudo conectar con el servidor ($servidor).');
      }
    }
  }

  Object? _decodificar(http.Response r) {
    Object? cuerpo;
    try {
      cuerpo = r.bodyBytes.isEmpty ? null : jsonDecode(utf8.decode(r.bodyBytes));
    } on FormatException {
      cuerpo = null;
    }
    if (r.statusCode >= 200 && r.statusCode < 300) return cuerpo;

    final errores = <String, List<String>>{};
    var mensaje = 'Error del servidor (${r.statusCode}).';
    if (cuerpo is Map<String, dynamic>) {
      if (cuerpo['detail'] case final String d) mensaje = d;
      if (cuerpo['error'] case final String e) mensaje = e;
      if (cuerpo['errores'] case final Map<String, dynamic> e) {
        e.forEach((campo, lista) => errores[campo] = (lista as List).map((x) => '$x').toList());
        mensaje = errores.values.expand((x) => x).join(' ');
      }
    }
    throw ErrorApi(mensaje, errores: errores, codigo: r.statusCode);
  }

  Map<String, String> _cabeceras(String token) => {
        'Authorization': 'Bearer $token',
        'Content-Type': 'application/json',
        'Accept': 'application/json',
      };

  Uri _uri(String ruta, [Map<String, String>? query]) =>
      Uri.parse('$servidor$ruta').replace(queryParameters: (query?.isEmpty ?? true) ? null : query);

  static String _normalizar(String url) {
    var u = url.trim();
    if (!u.startsWith('http://') && !u.startsWith('https://')) u = 'http://$u';
    while (u.endsWith('/')) {
      u = u.substring(0, u.length - 1);
    }
    return u;
  }
}
