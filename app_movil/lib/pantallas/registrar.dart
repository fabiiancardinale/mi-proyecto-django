import 'package:file_picker/file_picker.dart';
import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';
import 'package:url_launcher/url_launcher.dart';

import '../api/cliente_api.dart';
import '../formato.dart';
import '../tema.dart';
import '../widgets/tarjetas.dart';
import 'inicio.dart';
import 'lectura_boletas.dart';

/// Abre "Registrar consumo" con tres opciones: Boletas (las lee la IA), Manual y
/// Cargar Excel. "Boletas" aparece solo si el servidor tiene la lectura activa.
/// Devuelve el mensaje a mostrar si se guardó algo, o null si se canceló.
Future<String?> mostrarRegistro(
  BuildContext context, {
  required ClienteApi api,
  int? usuarioId,
  bool lectorActivo = false,
}) {
  return showModalBottomSheet<String>(
    context: context,
    isScrollControlled: true,
    showDragHandle: true,
    backgroundColor: Colores.superficie,
    builder: (contexto) => Padding(
      padding: EdgeInsets.only(bottom: MediaQuery.of(contexto).viewInsets.bottom),
      child: ConstrainedBox(
        constraints: BoxConstraints(maxHeight: MediaQuery.of(contexto).size.height * 0.88),
        child: _Registro(api: api, usuarioId: usuarioId, lectorActivo: lectorActivo),
      ),
    ),
  );
}

enum _Modo { boletas, manual, excel }

class _Registro extends StatefulWidget {
  const _Registro({required this.api, this.usuarioId, this.lectorActivo = false});

  final ClienteApi api;
  final int? usuarioId;
  final bool lectorActivo;

  @override
  State<_Registro> createState() => _RegistroState();
}

class _RegistroState extends State<_Registro> {
  late _Modo _modo = widget.lectorActivo ? _Modo.boletas : _Modo.manual;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    return SafeArea(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(20, 0, 20, 12),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Text('Registrar consumo', style: t.titleLarge?.copyWith(fontWeight: FontWeight.w600)),
                const SizedBox(height: 12),
                SegmentedButton<_Modo>(
                  showSelectedIcon: false,
                  segments: [
                    if (widget.lectorActivo)
                      const ButtonSegment(value: _Modo.boletas, label: Text('Boletas'), icon: Icon(Icons.receipt_long_outlined)),
                    const ButtonSegment(value: _Modo.manual, label: Text('Manual'), icon: Icon(Icons.edit_outlined)),
                    const ButtonSegment(value: _Modo.excel, label: Text('Excel'), icon: Icon(Icons.table_view_outlined)),
                  ],
                  selected: {_modo},
                  onSelectionChanged: (s) => setState(() => _modo = s.first),
                ),
              ],
            ),
          ),
          Flexible(
            child: switch (_modo) {
              _Modo.boletas => LecturaBoletas(api: widget.api, usuarioId: widget.usuarioId),
              _Modo.manual => _FormularioManual(api: widget.api, usuarioId: widget.usuarioId),
              _Modo.excel => _CargaExcel(api: widget.api, usuarioId: widget.usuarioId),
            },
          ),
        ],
      ),
    );
  }
}

// =============================================================== Manual

class _FormularioManual extends StatefulWidget {
  const _FormularioManual({required this.api, this.usuarioId});

  final ClienteApi api;
  final int? usuarioId;

  @override
  State<_FormularioManual> createState() => _FormularioManualState();
}

class _FormularioManualState extends State<_FormularioManual> {
  final _form = GlobalKey<FormState>();
  final _hoy = DateTime.now();
  late String _mes = meses[_hoy.month - 1].$1;
  late final _anio = TextEditingController(text: '${_hoy.year}');
  final _agua = TextEditingController();
  final _gas = TextEditingController();
  final _costo = TextEditingController();
  final _dia = TextEditingController();

  // Datos de la boleta (opcionales). Clave = nombre del campo en la API.
  final _boleta = {
    for (final c in [
      'boleta_numero', 'gas_bruto', 'descuento', 'iva',
      'lectura_anterior', 'lectura_actual', 'factor', 'dias', 'archivo_fuente',
    ])
      c: TextEditingController(),
  };
  final _fechas = <String, DateTime?>{'fecha_emision': null, 'periodo_desde': null, 'periodo_hasta': null};

  bool _guardando = false;
  String? _error;
  Map<String, List<String>> _erroresCampo = {};

  @override
  void dispose() {
    for (final c in [_anio, _agua, _gas, _costo, _dia, ..._boleta.values]) {
      c.dispose();
    }
    super.dispose();
  }

  String? _errorDe(String campo) => _erroresCampo[campo]?.join(' ');

  String? _validarNumero(String? v) {
    if ((v ?? '').trim().isEmpty) return null;
    final n = leerNumero(v!);
    if (n == null) return 'Número inválido';
    if (n < 0) return 'No puede ser negativo';
    return null;
  }

  bool get _hayErrorEnBoleta => _erroresCampo.keys.any((k) => _boleta.containsKey(k) || _fechas.containsKey(k));

  Future<void> _elegirFecha(String campo) async {
    final elegida = await showDatePicker(
      context: context,
      initialDate: _fechas[campo] ?? _hoy,
      firstDate: DateTime(2000),
      lastDate: DateTime(2100),
    );
    if (elegida != null) setState(() => _fechas[campo] = elegida);
  }

  Future<void> _guardar() async {
    setState(() {
      _error = null;
      _erroresCampo = {};
    });
    if (!_form.currentState!.validate()) return;

    final agua = leerNumero(_agua.text);
    final gas = leerNumero(_gas.text);
    final costo = leerNumero(_costo.text);
    if (agua == null && gas == null && costo == null) {
      setState(() => _error = 'Ingresa al menos el consumo de agua, el de gas o el costo.');
      return;
    }
    final desde = _fechas['periodo_desde'], hasta = _fechas['periodo_hasta'];
    if (desde != null && hasta != null && hasta.isBefore(desde)) {
      setState(() => _erroresCampo = {'periodo_hasta': ['El periodo no puede terminar antes de empezar.']});
      return;
    }

    String iso(DateTime d) => '${d.year}-${'${d.month}'.padLeft(2, '0')}-${'${d.day}'.padLeft(2, '0')}';
    final boleta = <String, Object?>{
      for (final MapEntry(:key, :value) in _boleta.entries)
        key: switch (key) {
          'boleta_numero' || 'archivo_fuente' => value.text.trim(),
          'dias' => int.tryParse(value.text),
          _ => leerNumero(value.text),
        },
      for (final MapEntry(:key, :value) in _fechas.entries) key: value == null ? null : iso(value),
    };

    setState(() => _guardando = true);
    try {
      await widget.api.registrarConsumo(
        anio: int.parse(_anio.text),
        mes: _mes,
        agua: agua,
        gas: gas,
        costo: costo,
        dia: int.tryParse(_dia.text),
        usuarioId: widget.usuarioId,
        boleta: boleta,
      );
      if (mounted) Navigator.of(context).pop('Consumo guardado');
    } on SesionExpirada catch (e) {
      if (mounted) await salir(context, widget.api, mensaje: e.mensaje);
    } on ErrorApi catch (e) {
      setState(() {
        _erroresCampo = e.errores;
        _error = e.errores.isEmpty ? e.mensaje : null;
      });
    } finally {
      if (mounted) setState(() => _guardando = false);
    }
  }

  static const _decimales = TextInputType.numberWithOptions(decimal: true);
  static final _soloNumeros = [FilteringTextInputFormatter.allow(RegExp(r'[0-9.,]'))];

  Widget _numero(TextEditingController c, String etiqueta, String campo, {String? prefijo, Widget? icono}) =>
      TextFormField(
        controller: c,
        keyboardType: _decimales,
        inputFormatters: _soloNumeros,
        decoration: InputDecoration(labelText: etiqueta, prefixText: prefijo, prefixIcon: icono, errorText: _errorDe(campo)),
        validator: _validarNumero,
      );

  Widget _fecha(String campo, String etiqueta) => InkWell(
        onTap: () => _elegirFecha(campo),
        child: InputDecorator(
          decoration: InputDecoration(
            labelText: etiqueta,
            errorText: _errorDe(campo),
            suffixIcon: _fechas[campo] == null
                ? const Icon(Icons.calendar_today_outlined, size: 18)
                : IconButton(
                    icon: const Icon(Icons.close, size: 18),
                    onPressed: () => setState(() => _fechas[campo] = null),
                  ),
          ),
          isEmpty: _fechas[campo] == null,
          child: Text(_fechas[campo] == null ? '' : fecha(_fechas[campo])),
        ),
      );

  Widget _par(Widget a, Widget b) => Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [Expanded(child: a), const SizedBox(width: 12), Expanded(child: b)],
      );

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    const separacion = SizedBox(height: 14);

    return SingleChildScrollView(
      padding: const EdgeInsets.fromLTRB(20, 4, 20, 20),
      child: Form(
        key: _form,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text('Si el mes ya existe, solo cambian los campos que completes.',
                style: t.bodySmall?.copyWith(color: Colores.textoSuave)),
            const SizedBox(height: 16),
            if (_error != null) ...[
              Aviso(texto: _error!, icono: Icons.error_outline, color: Colores.peligro, fondo: Colores.peligroSuave),
              separacion,
            ],
            Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Expanded(
                  flex: 3,
                  child: DropdownButtonFormField<String>(
                    initialValue: _mes,
                    decoration: InputDecoration(labelText: 'Mes', errorText: _errorDe('month')),
                    items: [for (final (codigo, nombre) in meses) DropdownMenuItem(value: codigo, child: Text(nombre))],
                    onChanged: (v) => setState(() => _mes = v ?? _mes),
                  ),
                ),
                const SizedBox(width: 12),
                Expanded(
                  flex: 2,
                  child: TextFormField(
                    controller: _anio,
                    keyboardType: TextInputType.number,
                    inputFormatters: [FilteringTextInputFormatter.digitsOnly],
                    decoration: InputDecoration(labelText: 'Año', errorText: _errorDe('year')),
                    validator: (v) {
                      final a = int.tryParse(v ?? '');
                      return a == null || a < 2000 || a > 2100 ? 'Año inválido' : null;
                    },
                  ),
                ),
              ],
            ),
            separacion,
            _par(
              _numero(_agua, 'Agua (m³)', 'm3_water',
                  icono: const Icon(Icons.water_drop_outlined, color: Colores.agua)),
              _numero(_gas, 'Gas (m³)', 'm3_gas',
                  icono: const Icon(Icons.local_fire_department_outlined, color: Colores.gas)),
            ),
            separacion,
            Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Expanded(flex: 3, child: _numero(_costo, 'Costo total (CLP)', 'cost', prefijo: '\$ ')),
                const SizedBox(width: 12),
                Expanded(
                  flex: 2,
                  child: TextFormField(
                    controller: _dia,
                    keyboardType: TextInputType.number,
                    inputFormatters: [FilteringTextInputFormatter.digitsOnly],
                    decoration: InputDecoration(labelText: 'Día', hintText: 'Opcional', errorText: _errorDe('day')),
                    validator: (v) {
                      if ((v ?? '').isEmpty) return null;
                      final d = int.tryParse(v!);
                      return d == null || d < 1 || d > 31 ? 'Entre 1 y 31' : null;
                    },
                  ),
                ),
              ],
            ),
            const SizedBox(height: 16),
            Container(
              decoration: BoxDecoration(
                color: Colores.fondo,
                border: Border.all(color: Colores.linea),
                borderRadius: BorderRadius.circular(12),
              ),
              child: Theme(
                data: Theme.of(context).copyWith(dividerColor: Colors.transparent),
                child: ExpansionTile(
                  key: ValueKey(_hayErrorEnBoleta),
                  initiallyExpanded: _hayErrorEnBoleta,
                  leading: const Icon(Icons.receipt_long_outlined),
                  title: const Text('Datos de la boleta'),
                  subtitle: const Text('Opcional'),
                  childrenPadding: const EdgeInsets.fromLTRB(14, 0, 14, 16),
                  children: [
                    _par(
                      TextFormField(
                        controller: _boleta['boleta_numero'],
                        keyboardType: TextInputType.number,
                        decoration: InputDecoration(labelText: 'N° boleta', errorText: _errorDe('boleta_numero')),
                      ),
                      _fecha('fecha_emision', 'Fecha de emisión'),
                    ),
                    separacion,
                    _par(_fecha('periodo_desde', 'Periodo desde'), _fecha('periodo_hasta', 'Periodo hasta')),
                    separacion,
                    _par(
                      _numero(_boleta['gas_bruto']!, 'Gas bruto', 'gas_bruto', prefijo: '\$ '),
                      _numero(_boleta['descuento']!, 'Descuento', 'descuento', prefijo: '\$ '),
                    ),
                    separacion,
                    _par(
                      _numero(_boleta['iva']!, 'IVA incluido', 'iva', prefijo: '\$ '),
                      _numero(_boleta['factor']!, 'Factor', 'factor'),
                    ),
                    separacion,
                    _par(
                      _numero(_boleta['lectura_anterior']!, 'Lectura anterior', 'lectura_anterior'),
                      _numero(_boleta['lectura_actual']!, 'Lectura actual', 'lectura_actual'),
                    ),
                    separacion,
                    _par(
                      TextFormField(
                        controller: _boleta['dias'],
                        keyboardType: TextInputType.number,
                        inputFormatters: [FilteringTextInputFormatter.digitsOnly],
                        decoration: InputDecoration(labelText: 'Días facturados', errorText: _errorDe('dias')),
                      ),
                      TextFormField(
                        controller: _boleta['archivo_fuente'],
                        decoration: InputDecoration(labelText: 'Archivo', errorText: _errorDe('archivo_fuente')),
                      ),
                    ),
                  ],
                ),
              ),
            ),
            const SizedBox(height: 22),
            FilledButton.icon(
              onPressed: _guardando ? null : _guardar,
              icon: _guardando
                  ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))
                  : const Icon(Icons.save_outlined),
              label: const Text('Guardar'),
            ),
          ],
        ),
      ),
    );
  }
}

// ========================================================= Cargar Excel

class _CargaExcel extends StatefulWidget {
  const _CargaExcel({required this.api, this.usuarioId});

  final ClienteApi api;
  final int? usuarioId;

  @override
  State<_CargaExcel> createState() => _CargaExcelState();
}

class _CargaExcelState extends State<_CargaExcel> {
  static const _tamanoMaximo = 5 * 1024 * 1024;

  String? _nombre;
  Uint8List? _bytes;
  Map<String, dynamic>? _previa;
  String _modo = 'solo_nuevos';
  bool _ocupado = false;
  String? _error;

  int get _total => _previa?['total'] as int? ?? 0;
  int get _nuevos => _previa?['nuevos'] as int? ?? 0;
  int get _existentes => _previa?['existentes'] as int? ?? 0;
  int get _aCargar => _modo == 'reemplazar' ? _total : _nuevos;

  Future<void> _elegir() async {
    setState(() => _error = null);
    final archivo = await FilePicker.pickFile(type: FileType.custom, allowedExtensions: ['xlsx', 'xlsm']);
    if (archivo == null) return;
    setState(() {
      _ocupado = true;
      _previa = null;
    });
    try {
      final bytes = await archivo.readAsBytes();
      if (bytes.length > _tamanoMaximo) throw ErrorApi('El archivo pesa más de 5 MB.');
      final previa = await widget.api.importarExcel(bytes: bytes, nombre: archivo.name, usuarioId: widget.usuarioId);
      setState(() {
        _nombre = archivo.name;
        _bytes = bytes;
        _previa = previa;
        _modo = 'solo_nuevos';
      });
    } on SesionExpirada catch (e) {
      if (mounted) await salir(context, widget.api, mensaje: e.mensaje);
    } on ErrorApi catch (e) {
      setState(() => _error = e.mensaje);
    } finally {
      if (mounted) setState(() => _ocupado = false);
    }
  }

  Future<void> _confirmar() async {
    setState(() {
      _ocupado = true;
      _error = null;
    });
    try {
      final r = await widget.api.importarExcel(
        bytes: _bytes!,
        nombre: _nombre!,
        modo: _modo,
        usuarioId: widget.usuarioId,
      );
      if (mounted) Navigator.of(context).pop(r['mensaje'] as String? ?? 'Excel cargado');
    } on SesionExpirada catch (e) {
      if (mounted) await salir(context, widget.api, mensaje: e.mensaje);
    } on ErrorApi catch (e) {
      setState(() => _error = e.mensaje);
    } finally {
      if (mounted) setState(() => _ocupado = false);
    }
  }

  Future<void> _plantilla() async {
    final ok = await launchUrl(widget.api.urlPlantilla, mode: LaunchMode.externalApplication);
    if (!ok && mounted) {
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('No se pudo abrir la plantilla.')));
    }
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final previa = _previa;

    return SingleChildScrollView(
      padding: const EdgeInsets.fromLTRB(20, 4, 20, 20),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (_error != null) ...[
            Aviso(texto: _error!, icono: Icons.error_outline, color: Colores.peligro, fondo: Colores.peligroSuave),
            const SizedBox(height: 14),
          ],
          if (previa == null) ...[
            _ZonaElegir(ocupado: _ocupado, alElegir: _elegir),
            const SizedBox(height: 12),
            Text(
              'Sirve la plantilla o un Excel propio con columnas como AÑO, MES, GAS, AGUA, TOTAL, '
              'N° BOLETA, DESDE, HASTA o FECHA EMISIÓN. Antes de guardar verás una vista previa.',
              style: t.bodySmall?.copyWith(color: Colores.textoSuave),
            ),
            Align(
              alignment: Alignment.centerLeft,
              child: TextButton.icon(
                onPressed: _plantilla,
                icon: const Icon(Icons.download_outlined, size: 18),
                label: const Text('Descargar plantilla'),
              ),
            ),
          ] else ...[
            Row(
              children: [
                const Icon(Icons.table_view, color: Color(0xFF1D7A45)),
                const SizedBox(width: 10),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(_nombre ?? '', style: t.titleSmall?.copyWith(fontWeight: FontWeight.w600)),
                      Text('Hoja «${previa['hoja']}»', style: t.bodySmall?.copyWith(color: Colores.textoSuave)),
                    ],
                  ),
                ),
                TextButton(onPressed: _ocupado ? null : _elegir, child: const Text('Cambiar')),
              ],
            ),
            const SizedBox(height: 10),
            Wrap(
              spacing: 6,
              runSpacing: 6,
              children: [
                _Chip('$_total mes${_total == 1 ? '' : 'es'}'),
                _Chip('$_nuevos nuevo${_nuevos == 1 ? '' : 's'}', color: Colores.ok),
                _Chip('$_existentes ya cargado${_existentes == 1 ? '' : 's'}', color: Colores.aviso),
              ],
            ),
            if ((previa['errores'] as List).isNotEmpty) ...[
              const SizedBox(height: 12),
              Aviso(
                texto: [
                  '${(previa['errores'] as List).length} fila(s) no se cargarán:',
                  ...(previa['errores'] as List).take(5).map((e) => '• $e'),
                ].join('\n'),
              ),
            ],
            if (_existentes > 0) ...[
              const SizedBox(height: 14),
              Text('$_existentes de estos meses ya están cargados. ¿Qué hacemos con ellos?',
                  style: t.titleSmall?.copyWith(fontWeight: FontWeight.w600)),
              RadioGroup<String>(
                groupValue: _modo,
                onChanged: (v) => setState(() => _modo = v ?? _modo),
                child: const Column(
                  children: [
                    RadioListTile(
                      value: 'solo_nuevos',
                      contentPadding: EdgeInsets.zero,
                      title: Text('Cargar solo los meses vacíos'),
                      subtitle: Text('Los meses ya cargados quedan como están.'),
                    ),
                    RadioListTile(
                      value: 'reemplazar',
                      contentPadding: EdgeInsets.zero,
                      title: Text('Reemplazar con los datos del Excel'),
                      subtitle: Text('Los meses ya cargados se sobrescriben con lo que trae el archivo.'),
                    ),
                  ],
                ),
              ),
            ],
            const SizedBox(height: 8),
            Container(
              decoration: BoxDecoration(
                border: Border.all(color: Colores.linea),
                borderRadius: BorderRadius.circular(12),
              ),
              child: Column(
                children: [
                  for (final (i, f) in (previa['filas'] as List).cast<Map<String, dynamic>>().indexed)
                    _FilaPrevia(f, primera: i == 0, omitida: f['existe'] == true && _modo == 'solo_nuevos'),
                ],
              ),
            ),
            const SizedBox(height: 18),
            FilledButton.icon(
              onPressed: _ocupado || _aCargar == 0 ? null : _confirmar,
              icon: _ocupado
                  ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))
                  : const Icon(Icons.check),
              label: Text(_aCargar == 0 ? 'No hay meses nuevos' : 'Cargar $_aCargar mes${_aCargar == 1 ? '' : 'es'}'),
            ),
          ],
        ],
      ),
    );
  }
}

class _ZonaElegir extends StatelessWidget {
  const _ZonaElegir({required this.ocupado, required this.alElegir});

  final bool ocupado;
  final VoidCallback alElegir;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    return InkWell(
      onTap: ocupado ? null : alElegir,
      borderRadius: BorderRadius.circular(14),
      child: Container(
        padding: const EdgeInsets.symmetric(vertical: 28, horizontal: 16),
        decoration: BoxDecoration(
          color: Colores.fondo,
          border: Border.all(color: Colores.linea, width: 1.5),
          borderRadius: BorderRadius.circular(14),
        ),
        child: Column(
          children: [
            if (ocupado)
              const SizedBox(width: 28, height: 28, child: CircularProgressIndicator(strokeWidth: 2.5))
            else
              const Icon(Icons.upload_file, size: 32, color: Colores.primario),
            const SizedBox(height: 8),
            Text(ocupado ? 'Leyendo el archivo…' : 'Elegir archivo Excel (.xlsx)',
                style: t.titleSmall?.copyWith(fontWeight: FontWeight.w600)),
          ],
        ),
      ),
    );
  }
}

class _Chip extends StatelessWidget {
  const _Chip(this.texto, {this.color = Colores.textoSuave});

  final String texto;
  final Color color;

  @override
  Widget build(BuildContext context) => Container(
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
        decoration: BoxDecoration(color: color.withValues(alpha: .1), borderRadius: BorderRadius.circular(99)),
        child: Text(texto, style: TextStyle(fontSize: 12.5, color: color, fontWeight: FontWeight.w500)),
      );
}

class _FilaPrevia extends StatelessWidget {
  const _FilaPrevia(this.f, {required this.primera, required this.omitida});

  final Map<String, dynamic> f;
  final bool primera;
  final bool omitida;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final existe = f['existe'] == true;
    double? n(String c) => (f[c] as num?)?.toDouble();
    final datos = [
      if (n('m3_water') != null) '${m3(n('m3_water'))} m³ agua',
      if (n('m3_gas') != null) '${m3(n('m3_gas'))} m³ gas',
      if (n('cost') != null) pesos(n('cost')),
    ].join(' · ');

    return Opacity(
      opacity: omitida ? .45 : 1,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
        decoration: BoxDecoration(border: primera ? null : const Border(top: BorderSide(color: Colores.linea))),
        child: Row(
          children: [
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text('${f['month_label']} ${f['year']}', style: t.bodyMedium?.copyWith(fontWeight: FontWeight.w600)),
                  if (datos.isNotEmpty) Text(datos, style: t.bodySmall?.copyWith(color: Colores.textoSuave)),
                ],
              ),
            ),
            _Chip(existe ? 'Ya cargado' : 'Nuevo', color: existe ? Colores.aviso : Colores.ok),
          ],
        ),
      ),
    );
  }
}
