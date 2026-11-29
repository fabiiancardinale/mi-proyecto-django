import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../api/cliente_api.dart';
import '../formato.dart';
import '../tema.dart';
import '../widgets/boleta.dart';
import '../widgets/tarjetas.dart';
import 'inicio.dart';

/// "Boletas" en Registrar consumo: se agregan fotos o PDF, la IA las lee en el
/// servidor y aparecen tarjetas editables (una por mes) para revisar y guardar.
class LecturaBoletas extends StatefulWidget {
  const LecturaBoletas({super.key, required this.api, this.usuarioId});

  final ClienteApi api;
  final int? usuarioId;

  @override
  State<LecturaBoletas> createState() => _LecturaBoletasState();
}

class _LecturaBoletasState extends State<LecturaBoletas> {
  static const _maximo = 12;

  final _archivos = <BoletaElegida>[];
  Map<String, dynamic>? _lectura;
  List<_FilaEditable> _filas = [];
  String _modo = 'solo_nuevos';
  bool _ocupado = false;
  String? _error;

  List<({List<int> bytes, String nombre})> get _enviar => [for (final a in _archivos) a.archivo];

  @override
  void dispose() {
    for (final f in _filas) {
      f.dispose();
    }
    super.dispose();
  }

  Future<void> _agregar() async {
    final nuevas = await elegirBoletas(context);
    if (nuevas.isEmpty) return;
    setState(() {
      _error = null;
      for (final b in nuevas) {
        if (_archivos.length >= _maximo) {
          _error = 'Puedes subir hasta $_maximo archivos a la vez.';
          break;
        }
        _archivos.add(b);
      }
    });
  }

  Future<void> _leer() async {
    setState(() {
      _ocupado = true;
      _error = null;
    });
    try {
      final r = await widget.api.leerBoletas(_enviar, usuarioId: widget.usuarioId);
      setState(() {
        _lectura = r;
        _modo = 'solo_nuevos';
        _filas = [for (final f in (r['filas'] as List).cast<Map<String, dynamic>>()) _FilaEditable(f)];
      });
    } on SesionExpirada catch (e) {
      if (mounted) await salir(context, widget.api, mensaje: e.mensaje);
    } on ErrorApi catch (e) {
      setState(() => _error = e.mensaje);
    } finally {
      if (mounted) setState(() => _ocupado = false);
    }
  }

  /// Solo para pruebas: muestra una lectura sin pasar por la IA.
  @visibleForTesting
  Future<void> probarConLectura(Map<String, dynamic> r) async => setState(() {
        _lectura = r;
        _filas = [for (final f in (r['filas'] as List).cast<Map<String, dynamic>>()) _FilaEditable(f)];
      });

  Future<void> _guardar() async {
    if (_filas.any((f) => f.mes == null || int.tryParse(f.anio.text) == null)) {
      setState(() => _error = 'Elige el mes y el año de todas las boletas.');
      return;
    }
    setState(() {
      _ocupado = true;
      _error = null;
    });
    try {
      final r = await widget.api.guardarBoletas(
        _enviar,
        [for (final f in _filas) f.revisada()],
        modo: _modo,
        usuarioId: widget.usuarioId,
      );
      if (mounted) Navigator.of(context).pop(r['mensaje'] as String? ?? 'Boletas guardadas');
    } on SesionExpirada catch (e) {
      if (mounted) await salir(context, widget.api, mensaje: e.mensaje);
    } on ErrorApi catch (e) {
      setState(() => _error = e.mensaje);
    } finally {
      if (mounted) setState(() => _ocupado = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final lectura = _lectura;
    return SingleChildScrollView(
      padding: const EdgeInsets.fromLTRB(20, 4, 20, 20),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (_error != null) ...[
            Aviso(texto: _error!, icono: Icons.error_outline, color: Colores.peligro, fondo: Colores.peligroSuave),
            const SizedBox(height: 14),
          ],
          if (lectura == null) ..._paso1(t) else ..._paso2(t, lectura),
        ],
      ),
    );
  }

  // ---------------------------------------------------- 1. Elegir y leer
  List<Widget> _paso1(TextTheme t) => [
        Text(
          'Agrega tus boletas: fotos o PDF. Puedes sumar varias, incluso las páginas de una misma boleta. '
          'Luego revisas lo que se leyó antes de guardar.',
          style: t.bodySmall?.copyWith(color: Colores.textoSuave),
        ),
        const SizedBox(height: 12),
        for (final (i, a) in _archivos.indexed)
          Container(
            margin: const EdgeInsets.only(bottom: 6),
            padding: const EdgeInsets.fromLTRB(12, 2, 2, 2),
            decoration: BoxDecoration(border: Border.all(color: Colores.linea), borderRadius: BorderRadius.circular(10)),
            child: Row(children: [
              Icon(a.esPdf ? Icons.picture_as_pdf_outlined : Icons.image_outlined, size: 20, color: Colores.primario),
              const SizedBox(width: 8),
              Expanded(child: Text(a.nombre, overflow: TextOverflow.ellipsis)),
              Text('${(a.bytes.length / 1024).round()} KB', style: t.bodySmall?.copyWith(color: Colores.textoSuave)),
              IconButton(
                tooltip: 'Quitar',
                icon: const Icon(Icons.close, size: 18),
                onPressed: _ocupado ? null : () => setState(() => _archivos.removeAt(i)),
              ),
            ]),
          ),
        OutlinedButton.icon(
          onPressed: _ocupado ? null : _agregar,
          icon: const Icon(Icons.add_a_photo_outlined),
          label: Text(_archivos.isEmpty ? 'Agregar boletas' : 'Agregar otra'),
        ),
        const SizedBox(height: 18),
        FilledButton.icon(
          onPressed: _ocupado || _archivos.isEmpty ? null : _leer,
          icon: _ocupado
              ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))
              : const Icon(Icons.auto_awesome),
          label: Text(_ocupado
              ? 'Leyendo tus boletas…'
              : (_archivos.length > 1 ? 'Leer ${_archivos.length} archivos' : 'Leer boleta')),
        ),
      ];

  // ------------------------------------------------- 2. Revisar y guardar
  List<Widget> _paso2(TextTheme t, Map<String, dynamic> lectura) {
    final noLeidos = (lectura['no_leidos'] as List).cast<String>();
    final existentes = lectura['existentes'] as int? ?? 0;
    final nombres = (lectura['archivos'] as List).cast<String>();
    return [
      Text('Revisa lo que se leyó y corrige si algo no cuadra.', style: t.bodySmall?.copyWith(color: Colores.textoSuave)),
      const SizedBox(height: 12),
      if (noLeidos.isNotEmpty) ...[
        Aviso(texto: 'No parecen boletas y no se guardarán: ${noLeidos.join(', ')}.'),
        const SizedBox(height: 12),
      ],
      if (existentes > 0) ...[
        Text(
          existentes == 1
              ? 'Uno de estos meses ya está cargado. ¿Qué hacemos con él?'
              : '$existentes de estos meses ya están cargados. ¿Qué hacemos con ellos?',
          style: t.titleSmall?.copyWith(fontWeight: FontWeight.w600),
        ),
        RadioGroup<String>(
          groupValue: _modo,
          onChanged: (v) => setState(() => _modo = v ?? _modo),
          child: const Column(children: [
            RadioListTile(
              value: 'solo_nuevos',
              contentPadding: EdgeInsets.zero,
              title: Text('Cargar solo los meses vacíos'),
              subtitle: Text('Los meses ya cargados conservan sus datos; solo se les adjunta la boleta.'),
            ),
            RadioListTile(
              value: 'reemplazar',
              contentPadding: EdgeInsets.zero,
              title: Text('Actualizar con lo que dicen las boletas'),
              subtitle: Text('Los datos leídos reemplazan a los cargados en esos meses.'),
            ),
          ]),
        ),
      ],
      if (_filas.isEmpty)
        const Padding(
          padding: EdgeInsets.symmetric(vertical: 20),
          child: Text('No se encontraron boletas en los archivos. Prueba con una foto más nítida o usa Manual.',
              textAlign: TextAlign.center),
        ),
      for (final f in _filas)
        _TarjetaFila(
          fila: f,
          nombres: nombres,
          alQuitar: () => setState(() {
            _filas.remove(f);
            f.dispose();
          }),
          alCambiar: () => setState(() {}),
        ),
      const SizedBox(height: 8),
      Wrap(alignment: WrapAlignment.spaceBetween, crossAxisAlignment: WrapCrossAlignment.center, children: [
        TextButton.icon(
          onPressed: _ocupado ? null : () => setState(() => _lectura = null),
          icon: const Icon(Icons.arrow_back),
          label: const Text('Volver'),
        ),
        FilledButton.icon(
          onPressed: _ocupado || _filas.isEmpty ? null : _guardar,
          icon: _ocupado
              ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))
              : const Icon(Icons.check),
          label: Text(_filas.length == 1 ? 'Guardar 1 mes' : 'Guardar ${_filas.length} meses'),
        ),
      ]),
    ];
  }
}

/// Estado editable de una fila leída por la IA.
class _FilaEditable {
  _FilaEditable(this.original)
      : mes = original['month'] as String?,
        anio = TextEditingController(text: '${original['year'] ?? ''}'),
        campos = {
          for (final c in _campos) c.$1: TextEditingController(text: _texto(original[c.$1])),
        };

  static const _campos = [
    ('m3_gas', 'Gas (m³)', true),
    ('m3_water', 'Agua (m³)', true),
    ('cost', 'Costo', true),
    ('boleta_numero', 'N° boleta', false),
  ];

  final Map<String, dynamic> original;
  String? mes;
  final TextEditingController anio;
  final Map<String, TextEditingController> campos;
  bool mesCambiado = false;

  static String _texto(Object? v) {
    if (v == null) return '';
    if (v is num) return v == v.roundToDouble() ? '${v.round()}' : '$v';
    return '$v';
  }

  /// Lo que se envía a guardar: lo leído con las correcciones del usuario.
  Map<String, dynamic> revisada() {
    final r = Map<String, dynamic>.from(original)
      ..removeWhere((k, _) => const {'dudas', 'month_label', 'existe', 'servicios', 'empresa'}.contains(k));
    r['month'] = mes;
    r['year'] = int.tryParse(anio.text);
    campos.forEach((c, ctl) {
      final v = ctl.text.trim();
      r[c] = v.isEmpty ? null : (c == 'boleta_numero' ? v : leerNumero(v));
    });
    return r;
  }

  void dispose() {
    anio.dispose();
    for (final c in campos.values) {
      c.dispose();
    }
  }
}

class _TarjetaFila extends StatelessWidget {
  const _TarjetaFila({required this.fila, required this.nombres, required this.alQuitar, required this.alCambiar});

  final _FilaEditable fila;
  final List<String> nombres;
  final VoidCallback alQuitar;
  final VoidCallback alCambiar;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final o = fila.original;
    final dudas = (o['dudas'] as List? ?? const []).cast<String>();
    final servicios = (o['servicios'] as List? ?? const [])
        .map((s) => switch (s) { 'gas' => 'Gas', 'agua' => 'Agua', _ => '$s' })
        .join(' + ');
    final archivos = [for (final i in (o['archivos'] as List).cast<int>()) if (i < nombres.length) nombres[i]];
    final existe = o['existe'] == true;
    final periodo = [o['periodo_desde'], o['periodo_hasta']]
        .whereType<String>()
        .map((d) => diaMes(DateTime.tryParse(d)))
        .join('–');

    final (etiqueta, color) = fila.mes == null
        ? ('Elige el mes', Colores.aviso)
        : fila.mesCambiado
            ? ('Mes cambiado', Colores.primario)
            : (existe ? ('Ya cargado', Colores.aviso) : ('Nuevo', Colores.ok));

    return Container(
      margin: const EdgeInsets.only(bottom: 12),
      padding: const EdgeInsets.fromLTRB(12, 10, 12, 12),
      decoration: BoxDecoration(border: Border.all(color: Colores.linea), borderRadius: BorderRadius.circular(14)),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(children: [
            Expanded(
              flex: 5,
              child: DropdownButtonFormField<String>(
                initialValue: fila.mes,
                isDense: true,
                isExpanded: true,
                decoration: const InputDecoration(labelText: 'Mes'),
                items: [for (final (c, n) in meses) DropdownMenuItem(value: c, child: Text(n))],
                onChanged: (v) {
                  fila.mes = v;
                  fila.mesCambiado = true;
                  alCambiar();
                },
              ),
            ),
            const SizedBox(width: 8),
            Expanded(
              flex: 2,
              child: TextField(
                controller: fila.anio,
                keyboardType: TextInputType.number,
                inputFormatters: [FilteringTextInputFormatter.digitsOnly],
                decoration: const InputDecoration(labelText: 'Año', isDense: true),
                onChanged: (_) {
                  fila.mesCambiado = true;
                  alCambiar();
                },
              ),
            ),
            IconButton(tooltip: 'No guardar este mes', icon: const Icon(Icons.delete_outline), onPressed: alQuitar),
          ]),
          const SizedBox(height: 6),
          Wrap(spacing: 6, runSpacing: 4, crossAxisAlignment: WrapCrossAlignment.center, children: [
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
              decoration: BoxDecoration(color: color.withValues(alpha: .12), borderRadius: BorderRadius.circular(99)),
              child: Text(etiqueta, style: TextStyle(fontSize: 12, color: color, fontWeight: FontWeight.w600)),
            ),
            Text(
              [if (servicios.isNotEmpty) servicios, if (periodo.isNotEmpty) periodo, archivos.join(', ')].join(' · '),
              style: t.bodySmall?.copyWith(color: Colores.textoSuave),
            ),
          ]),
          const SizedBox(height: 10),
          Wrap(spacing: 10, runSpacing: 10, children: [
            for (final (c, etiquetaCampo, numero) in _FilaEditable._campos)
              SizedBox(
                width: 140,
                child: TextField(
                  controller: fila.campos[c],
                  keyboardType: numero ? const TextInputType.numberWithOptions(decimal: true) : TextInputType.text,
                  decoration: InputDecoration(
                    labelText: etiquetaCampo,
                    isDense: true,
                    prefixText: c == 'cost' ? '\$ ' : null,
                  ),
                ),
              ),
          ]),
          if (dudas.isNotEmpty) ...[
            const SizedBox(height: 10),
            Container(
              padding: const EdgeInsets.all(10),
              decoration: BoxDecoration(color: Colores.avisoSuave, borderRadius: BorderRadius.circular(10)),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  for (final d in dudas)
                    Text('• $d', style: t.bodySmall?.copyWith(color: const Color(0xFF8A4A03))),
                ],
              ),
            ),
          ],
        ],
      ),
    );
  }
}
