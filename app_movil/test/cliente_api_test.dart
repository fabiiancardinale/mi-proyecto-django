import 'dart:convert';

import 'package:ematel_app/api/cliente_api.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

http.Response _json(Object cuerpo, [int codigo = 200]) =>
    http.Response.bytes(utf8.encode(jsonEncode(cuerpo)), codigo, headers: {'content-type': 'application/json'});

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUp(() => FlutterSecureStorage.setMockInitialValues({}));

  test('inicia sesión, guarda tokens y normaliza el servidor', () async {
    final api = ClienteApi(cliente: MockClient((r) async {
      expect(r.url.toString(), 'http://82.25.79.89/api/auth/token/');
      return _json({'access': 'a1', 'refresh': 'r1'});
    }));
    await api.iniciarSesion('hotel', 'x', servidor: '82.25.79.89/');
    expect(api.tieneSesion, isTrue);

    final otra = ClienteApi();
    expect(await otra.cargar(), isTrue);
    expect(otra.servidor, 'http://82.25.79.89');
  });

  test('ignora el servidor que guardaban las versiones anteriores', () async {
    // Mismo servidor que el fijo: la sesión sigue.
    FlutterSecureStorage.setMockInitialValues({'access': 'a', 'refresh': 'r', 'servidor': '$servidorPorDefecto/'});
    final igual = ClienteApi();
    expect(await igual.cargar(), isTrue);
    expect(igual.servidor, servidorPorDefecto);

    // Otro servidor (p. ej. uno de pruebas): se cierra la sesión.
    FlutterSecureStorage.setMockInitialValues({'access': 'a', 'refresh': 'r', 'servidor': 'http://192.168.1.50:8000'});
    final otro = ClienteApi();
    expect(await otro.cargar(), isFalse);
    expect(otro.servidor, servidorPorDefecto);
    expect(await const FlutterSecureStorage().read(key: 'servidor'), isNull);
  });

  test('si la conexión se corta una vez, reintenta y funciona', () async {
    var llamadas = 0;
    final api = ClienteApi(cliente: MockClient((r) async {
      llamadas++;
      if (llamadas == 1) throw http.ClientException('Connection closed before full header was received');
      return _json({'access': 'a1', 'refresh': 'r1'});
    }));
    await api.iniciarSesion('hotel', 'x', servidor: 'http://s');
    expect(api.tieneSesion, isTrue);
    expect(llamadas, 2);
  });

  test('si la conexión falla dos veces, muestra el error', () async {
    var llamadas = 0;
    final api = ClienteApi(cliente: MockClient((r) async {
      llamadas++;
      throw http.ClientException('Connection refused');
    }));
    await expectLater(
      api.iniciarSesion('hotel', 'x', servidor: 'http://s'),
      throwsA(isA<ErrorApi>().having((e) => e.mensaje, 'mensaje', contains('No se pudo conectar'))),
    );
    expect(llamadas, 2);
  });

  test('credenciales malas dan un mensaje claro', () async {
    final api = ClienteApi(cliente: MockClient((_) async => _json({'detail': 'x'}, 401)));
    expect(
      () => api.iniciarSesion('hotel', 'mala', servidor: 'http://s'),
      throwsA(isA<ErrorApi>().having((e) => e.mensaje, 'mensaje', contains('incorrectos'))),
    );
  });

  test('renueva el token caducado y reintenta', () async {
    final rutas = <String>[];
    final api = ClienteApi(cliente: MockClient((r) async {
      rutas.add('${r.method} ${r.url.path} ${r.headers['Authorization'] ?? ''}'.trim());
      if (r.url.path == '/api/auth/token/') return _json({'access': 'viejo', 'refresh': 'r1'});
      if (r.url.path == '/api/auth/refresh/') return _json({'access': 'nuevo'});
      if (r.headers['Authorization'] == 'Bearer viejo') return _json({'detail': 'expirado'}, 401);
      return _json([]);
    }));
    await api.iniciarSesion('jefe', 'x', servidor: 'http://s');
    expect(await api.clientes(), isEmpty);
    expect(rutas, [
      'POST /api/auth/token/',
      'GET /api/clientes/ Bearer viejo',
      'POST /api/auth/refresh/',
      'GET /api/clientes/ Bearer nuevo',
    ]);
  });

  test('si el refresh también caducó, pide iniciar sesión otra vez', () async {
    FlutterSecureStorage.setMockInitialValues({'access': 'a', 'refresh': 'r'});
    final api = ClienteApi(cliente: MockClient((r) async => _json({'detail': 'x'}, 401)));
    await api.cargar();
    await expectLater(api.panel(), throwsA(isA<SesionExpirada>()));
    expect(api.tieneSesion, isFalse);
  });

  test('registrar envía solo los campos con valor y muestra errores del servidor', () async {
    Map<String, dynamic>? enviado;
    final api = ClienteApi(cliente: MockClient((r) async {
      if (r.url.path == '/api/auth/token/') return _json({'access': 'a', 'refresh': 'r'});
      enviado = jsonDecode(r.body) as Map<String, dynamic>;
      if (enviado!['month'] == 'xyz') {
        return _json({'errores': {'month': ['Mes inválido.']}}, 400);
      }
      return _json({'creado': false, 'registro': {}});
    }));
    await api.iniciarSesion('hotel', 'x', servidor: 'http://s');

    expect((await api.registrarConsumo(anio: 2026, mes: 'nov', gas: 120.5)).creado, isFalse);
    expect(enviado, {'year': 2026, 'month': 'nov', 'm3_gas': 120.5});

    await expectLater(
      api.registrarConsumo(anio: 2026, mes: 'xyz', gas: 1),
      throwsA(isA<ErrorApi>().having((e) => e.errores['month'], 'errores', ['Mes inválido.'])),
    );
  });

  test('registrar envía los datos de la boleta que tienen valor', () async {
    Map<String, dynamic>? enviado;
    final api = ClienteApi(cliente: MockClient((r) async {
      if (r.url.path == '/api/auth/token/') return _json({'access': 'a', 'refresh': 'r'});
      enviado = jsonDecode(r.body) as Map<String, dynamic>;
      return _json({'creado': true, 'registro': {}});
    }));
    await api.iniciarSesion('hotel', 'x', servidor: 'http://s');

    await api.registrarConsumo(
      anio: 2026,
      mes: 'oct',
      costo: 6445906,
      boleta: {'boleta_numero': '66197181', 'fecha_emision': '2026-10-21', 'factor': null, 'archivo_fuente': ''},
    );
    expect(enviado, {
      'year': 2026,
      'month': 'oct',
      'cost': 6445906,
      'boleta_numero': '66197181',
      'fecha_emision': '2026-10-21',
    });
  });

  test('importar Excel: vista previa sin modo y confirmación con modo', () async {
    final pedidos = <String>[];
    final api = ClienteApi(cliente: MockClient((r) async {
      if (r.url.path == '/api/auth/token/') return _json({'access': 'a', 'refresh': 'r'});
      expect(r.url.path, '/api/consumption/importar/');
      expect(r.headers['content-type'], startsWith('multipart/form-data'));
      final cuerpo = latin1.decode(r.bodyBytes);
      expect(cuerpo, contains('filename="consumos.xlsx"'));
      final confirmar = cuerpo.contains('name="confirmar"');
      pedidos.add(confirmar ? 'confirmar ${cuerpo.contains('reemplazar') ? 'reemplazar' : '?'}' : 'previa');
      if (!confirmar) return _json({'total': 2, 'nuevos': 1, 'existentes': 1, 'filas': [], 'errores': []});
      return _json({'ok': true, 'creados': 1, 'actualizados': 1, 'omitidos': 0, 'mensaje': 'Excel cargado'});
    }));
    await api.iniciarSesion('hotel', 'x', servidor: 'http://s');

    final previa = await api.importarExcel(bytes: [80, 75, 3, 4], nombre: 'consumos.xlsx');
    expect(previa['existentes'], 1);
    final r = await api.importarExcel(bytes: [80, 75, 3, 4], nombre: 'consumos.xlsx', modo: 'reemplazar');
    expect(r['mensaje'], 'Excel cargado');
    expect(pedidos, ['previa', 'confirmar reemplazar']);
  });

  test('boletas: subir varias (multipart), enlace temporal y quitar', () async {
    final pedidos = <String>[];
    final api = ClienteApi(cliente: MockClient((r) async {
      if (r.url.path == '/api/auth/token/') return _json({'access': 'a', 'refresh': 'r'});
      pedidos.add('${r.method} ${r.url.path}');
      if (r.method == 'POST') {
        final cuerpo = latin1.decode(r.bodyBytes);
        expect(cuerpo, contains('filename="frente.jpg"'));
        expect(cuerpo, contains('filename="reverso.jpg"'));
        return _json({'boletas': [11, 12]}, 201);
      }
      if (r.method == 'GET') return _json({'url': 'http://s/boleta/abc/'});
      return http.Response('', 204);
    }));
    await api.iniciarSesion('hotel', 'x', servidor: 'http://s');

    final ids = await api.subirBoletas(7, [
      (bytes: [0xff, 0xd8, 0xff], nombre: 'frente.jpg'),
      (bytes: [0xff, 0xd8, 0xff], nombre: 'reverso.jpg'),
    ]);
    expect(ids, [11, 12]);
    expect(await api.enlaceBoleta(11), Uri.parse('http://s/boleta/abc/'));
    await api.quitarBoleta(12);
    expect(pedidos, [
      'POST /api/consumption/7/boletas/',
      'GET /api/boletas/11/',
      'DELETE /api/boletas/12/',
    ]);
  });

  test('leer y guardar boletas: misma lista de archivos y filas revisadas en JSON', () async {
    final pedidos = <String>[];
    final api = ClienteApi(cliente: MockClient((r) async {
      if (r.url.path == '/api/auth/token/') return _json({'access': 'a', 'refresh': 'r'});
      final cuerpo = utf8.decode(r.bodyBytes, allowMalformed: true);
      pedidos.add(r.url.path);
      expect(cuerpo, contains('filename="gas.pdf"'));
      expect(cuerpo, contains('name="user_id"'));
      if (r.url.path.endsWith('/leer/')) {
        return _json({'filas': [{'year': 2026, 'month': 'sep', 'archivos': [0]}], 'archivos': ['gas.pdf'],
            'no_leidos': [], 'existentes': 0});
      }
      expect(cuerpo, contains('"month":"sep"'));
      expect(cuerpo, contains('reemplazar'));
      return _json({'ok': true, 'mensaje': 'Boletas guardadas: 1 mes nuevo.'});
    }));
    await api.iniciarSesion('jefe', 'x', servidor: 'http://s');
    final archivos = [(bytes: [0x25, 0x50, 0x44, 0x46], nombre: 'gas.pdf')];

    final lectura = await api.leerBoletas(archivos, usuarioId: 3);
    final filas = (lectura['filas'] as List).cast<Map<String, dynamic>>();
    final r = await api.guardarBoletas(archivos, filas, modo: 'reemplazar', usuarioId: 3);
    expect(r['mensaje'], contains('Boletas guardadas'));
    expect(pedidos, ['/api/consumption/boletas/leer/', '/api/consumption/boletas/guardar/']);
  });

  test('si la lectura no está configurada, el error del servidor llega tal cual', () async {
    final api = ClienteApi(cliente: MockClient((r) async {
      if (r.url.path == '/api/auth/token/') return _json({'access': 'a', 'refresh': 'r'});
      return _json({'error': 'La lectura automática no está configurada.'}, 503);
    }));
    await api.iniciarSesion('hotel', 'x', servidor: 'http://s');
    await expectLater(
      api.leerBoletas([(bytes: [1], nombre: 'a.jpg')]),
      throwsA(isA<ErrorApi>().having((e) => e.mensaje, 'mensaje', contains('no está configurada'))),
    );
  });

  test('registrar devuelve el id del mes para adjuntar la boleta', () async {
    final api = ClienteApi(cliente: MockClient((r) async {
      if (r.url.path == '/api/auth/token/') return _json({'access': 'a', 'refresh': 'r'});
      return _json({'creado': true, 'registro': {'id': 42}}, 201);
    }));
    await api.iniciarSesion('hotel', 'x', servidor: 'http://s');
    final r = await api.registrarConsumo(anio: 2026, mes: 'nov', gas: 1);
    expect((r.creado, r.id), (true, 42));
  });

  test('importar Excel muestra el error del servidor', () async {
    final api = ClienteApi(cliente: MockClient((r) async {
      if (r.url.path == '/api/auth/token/') return _json({'access': 'a', 'refresh': 'r'});
      return _json({'error': 'No se pudo abrir el archivo.'}, 400);
    }));
    await api.iniciarSesion('hotel', 'x', servidor: 'http://s');
    await expectLater(
      api.importarExcel(bytes: [1], nombre: 'x.xlsx'),
      throwsA(isA<ErrorApi>().having((e) => e.mensaje, 'mensaje', 'No se pudo abrir el archivo.')),
    );
  });

  test('administración: editar usa PATCH y eliminar acepta respuesta vacía', () async {
    final vistas = <String>[];
    final api = ClienteApi(cliente: MockClient((r) async {
      if (r.url.path == '/api/auth/token/') return _json({'access': 'a', 'refresh': 'r'});
      vistas.add('${r.method} ${r.url.path} ${r.body}');
      if (r.method == 'DELETE') return http.Response('', 204);
      return _json({'id': 7, 'username': 'hotel', 'link': 'https://w/1', 'es_admin': false, 'is_active': true});
    }));
    await api.iniciarSesion('jefe', 'x', servidor: 'http://s');

    final f = await api.editarCliente(7, {'link': 'https://w/1'});
    expect(f.link, 'https://w/1');
    expect(f.tieneLink, isTrue);
    await api.eliminarCliente(7);
    expect(vistas, ['PATCH /api/clientes/7/ {"link":"https://w/1"}', 'DELETE /api/clientes/7/ ']);
  });
}
