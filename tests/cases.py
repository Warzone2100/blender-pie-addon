#!/usr/bin/python3
# -*- coding: utf-8 -*- #

# ##### BEGIN GPL LICENSE BLOCK #####
#
#  This program is free software; you can redistribute it and/or
#  modify it under the terms of the GNU General Public License
#  as published by the Free Software Foundation; either version 2
#  of the License, or (at your option) any later version.
#
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License
#  along with this program; if not, write to the Free Software Foundation,
#  Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301, USA.
#
# ##### END GPL LICENSE BLOCK #####

"""The tests themselves.

Each one stands for something the game gets wrong quietly when the add-on
gets it wrong, so the comment on each says what breaks rather than what is
being called.

The .pie reader here is deliberately separate from the importer's, so that
a test compares the file against an independent reading of it.
"""

import math
import os
import sys
import tempfile

import bpy

# filled in by the runner
ADDON = None
CORPUS = None

OUT = os.path.join(tempfile.gettempdir(), 'pie_addon_tests')


class Skip(Exception):
    """Raised by a test which needs something it was not given."""


# ----------------------------------------------------------- reading back ---

class Level():
    def __init__(self):
        self.points = []
        self.polys = []
        self.flags = []
        self.normals = []
        self.connectors = []
        self.declaredNormals = 0
        self.declaredPoints = None
        self.declaredPolygons = None


def readPie(path):
    """Return (directives, levels) of a .pie, without using the add-on."""
    with open(path, 'r') as fh:
        lines = fh.read().split('\n')

    directives = []
    levels = []
    level = None
    ii = 0

    while ii < len(lines):
        tokens = lines[ii].split('#')[0].split()
        ii += 1

        if not tokens:
            continue

        key = tokens[0].upper()

        if key in ('PIE', 'TYPE', 'INTERPOLATE', 'LEVELS', 'EVENT',
                   'TEXTURE', 'TCMASK', 'NORMALMAP', 'SPECULARMAP'):
            directives.append(tokens)
            continue

        if key == 'LEVEL':
            level = Level()
            levels.append(level)
            continue

        if level is None:
            continue

        if key == 'POINTS':
            level.declaredPoints = int(tokens[1])
            for _ in range(level.declaredPoints):
                level.points.append(
                    tuple(float(v) for v in lines[ii].split()[:3])
                )
                ii += 1
        elif key == 'CONNECTORS':
            for _ in range(int(tokens[1])):
                level.connectors.append(
                    tuple(round(float(v), 3) for v in lines[ii].split()[:3])
                )
                ii += 1
        elif key == 'NORMALS':
            level.declaredNormals = int(tokens[1])
            for _ in range(level.declaredNormals):
                values = [float(v) for v in lines[ii].split()]
                level.normals.append(
                    [tuple(values[3 * k:3 * k + 3]) for k in range(3)]
                )
                ii += 1
        elif key in ('POLYGONS', 'SHADOWPOLYGONS'):
            count = int(tokens[1])

            if key == 'POLYGONS':
                level.declaredPolygons = count

            for _ in range(count):
                values = lines[ii].split()
                ii += 1

                if key != 'POLYGONS':
                    continue

                level.flags.append(values[0])
                level.polys.append([int(v) for v in values[2:5]])

    return directives, levels


def faceNormal(points, idx):
    p0, p1, p2 = [points[i] for i in idx]
    u = [p1[i] - p0[i] for i in range(3)]
    v = [p2[i] - p0[i] for i in range(3)]
    n = (u[1] * v[2] - u[2] * v[1],
         u[2] * v[0] - u[0] * v[2],
         u[0] * v[1] - u[1] * v[0])
    length = math.sqrt(sum(c * c for c in n))
    return None if length < 1e-9 else [c / length for c in n]


# -------------------------------------------------------------- scaffolding ---

def check(condition, message):
    if not condition:
        raise AssertionError(message)


def outDir():
    os.makedirs(OUT, exist_ok=True)
    return OUT


def emptyScene(materials=False):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.pie_import_prop.createMaterials = materials


def writeFile(name, body):
    path = os.path.join(outDir(), name)

    with open(path, 'w') as fh:
        fh.write(body)

    return path


def importPie(path):
    ADDON.importer.pie_import(bpy.context.scene, path)


def exportPie(name=None):
    """Export every root in the scene and return the path of the first."""
    roots = [ob for ob in bpy.data.objects
             if ob.pie_object_prop.pieType == 'ROOT']
    check(roots, 'no root object in the scene')
    ADDON.exporter.pie_export(bpy.context.scene, outDir() + os.sep, roots)
    return os.path.join(outDir(), (name or roots[0].name) + '.pie')


def roundTrip(name, body):
    """Write a .pie, import it, export it, return both readings."""
    source = writeFile(name + '.pie', body)
    emptyScene()
    importPie(source)
    return readPie(source), readPie(exportPie(name))


def makeModel(name, primitive='cube', **kwargs):
    """Build a model around a fresh primitive and return its root."""
    getattr(bpy.ops.mesh, 'primitive_' + primitive + '_add')(**kwargs)
    ob = bpy.context.object
    bpy.ops.object.select_all(action='DESELECT')
    ob.select_set(True)
    bpy.context.view_layer.objects.active = ob
    bpy.ops.pie.make_model(name=name, applyTransforms=True,
                           readMaterials=False)
    return ob


MINIMAL = """PIE 3
TYPE 200
TEXTURE 0 page-1-test.png 0 0
LEVELS 1
LEVEL 1
POINTS 3
\t0 0 0
\t100 0 0
\t0 100 0
POLYGONS 1
\t200 3 0 1 2 0 0 1 0 0 1
"""


# ------------------------------------------------------------------ parsing ---

def test_comments_and_blank_lines():
    """An indented comment used to reach the token split with nothing in
    it, and the importer raised IndexError on a valid file."""
    body = MINIMAL.replace('LEVELS 1', '   # an indented comment\n\nLEVELS 1')
    source, exported = roundTrip('comments', body)
    check(len(exported[1]) == 1, 'expected one level')
    check(exported[1][0].declaredPolygons == 1, 'expected one polygon')
    return 'comment before a directive'


def test_malformed_line_names_its_position():
    """A bad value used to raise out of the importer with no idea which
    file or line it came from."""
    body = MINIMAL.replace('\t100 0 0', '\t100 0 x')
    path = writeFile('malformed.pie', body)
    emptyScene()

    try:
        importPie(path)
    except ValueError as err:
        text = str(err)
        check('malformed.pie' in text, 'error does not name the file: ' + text)
        check('line 8' in text, 'error does not name the line: ' + text)
        return text.split(':')[0]

    raise AssertionError('a malformed file imported without complaint')


def test_deprecated_directives_end_the_block():
    """MATERIALS and SHADERS were not in the directive list, so the parser
    kept reading the previous block and swallowed their values."""
    body = MINIMAL.replace(
        'POINTS 3', 'MATERIALS 0.5 0.5 0.5 1.0\nSHADERS 2 a.vert b.frag\nPOINTS 3'
    )
    source, exported = roundTrip('deprecated', body)
    check(exported[1][0].declaredPoints == 3,
          'points were lost around the deprecated directives')
    return 'MATERIALS and SHADERS skipped'


# -------------------------------------------------------------------- flags ---

def test_type_flags_roll_and_pitch():
    """TYPE bit 0x10 is roll and 0x20 is pitch. The importer had them the
    other way round, so every round trip exchanged the two."""
    for value, roll, pitch in (('210', True, False), ('220', False, True)):
        body = MINIMAL.replace('TYPE 200', 'TYPE ' + value)
        source, exported = roundTrip('type' + value, body)

        root = [ob for ob in bpy.data.objects
                if ob.pie_object_prop.pieType == 'ROOT'][0]
        check(root.pie_object_prop.roll == roll,
              'TYPE {v}: roll should be {r}'.format(v=value, r=roll))
        check(root.pie_object_prop.pitch == pitch,
              'TYPE {v}: pitch should be {p}'.format(v=value, p=pitch))

        written = [d for d in exported[0] if d[0] == 'TYPE'][0]
        check(written[1] == value,
              'TYPE {v} came back as {w}'.format(v=value, w=written[1]))

    return '0x10 roll, 0x20 pitch'


def test_polygon_flags_are_hexadecimal():
    """The game reads the flags with %x and tests two bits. Comparing the
    field to a decimal literal missed every other combination."""
    body = MINIMAL.replace(
        '\t200 3 0 1 2 0 0 1 0 0 1',
        '\t4200 3 0 1 2 4 100 0.5 0.5 0 0 1 0 0 1'
    )
    source, exported = roundTrip('texanim', body)

    check(exported[1][0].flags == ['4200'],
          'animated polygon came back as ' + str(exported[1][0].flags))

    ob = [o for o in bpy.data.objects
          if o.pie_object_prop.pieType == 'LEVEL'][0]
    check(len(ob.pie_tex_anim_grps) == 1,
          'the animated polygon did not produce a texture animation group')

    return 'texanim bit read as a bit'


def test_polygon_flags_unknown_bits_reported():
    """A bit the format does not define is dropped, which is worth saying
    rather than doing quietly."""
    body = MINIMAL.replace('\t200 3', '\t1200 3')
    path = writeFile('unknownbit.pie', body)
    emptyScene()
    importPie(path)

    check(ADDON.importer.warnings,
          'an undefined polygon flag bit was not reported')
    check('1200' in ADDON.importer.warnings[0],
          'the report does not name the value: '
          + ADDON.importer.warnings[0])

    return 'undefined bits reported'


def test_polygon_line_length_checked():
    """A polygon claiming animation without carrying it used to raise an
    IndexError out of the importer, past everything catching errors."""
    body = MINIMAL.replace('\t200 3', '\t4200 3')
    path = writeFile('shorttexanim.pie', body)
    emptyScene()

    try:
        importPie(path)
    except ValueError as err:
        check('4200' in str(err), 'error does not name the flags: ' + str(err))
        return 'short animated line rejected'

    raise AssertionError('a short animated polygon line was accepted')


# ------------------------------------------------------------------ geometry ---

def test_level_order_survives_ten_levels():
    """Blender lists children alphabetically, so a model with ten or more
    levels came back as level 1, 10, 11, 2 and so on."""
    count = 12
    body = ['PIE 3', 'TYPE 200', 'LEVELS {n}'.format(n=count)]

    for ii in range(count):
        body += [
            'LEVEL {n}'.format(n=ii + 1),
            'POINTS 3',
            '\t{n} 0 0'.format(n=ii),
            '\t100 0 0',
            '\t0 100 0',
            'POLYGONS 1',
            '\t200 3 0 1 2 0 0 1 0 0 1',
        ]

    source, exported = roundTrip('levels', '\n'.join(body) + '\n')
    check(len(exported[1]) == count,
          'expected {n} levels'.format(n=count))

    for ii, level in enumerate(exported[1]):
        check(round(level.points[0][0]) == ii,
              'level {n} holds the geometry of level {g}'
              .format(n=ii + 1, g=round(level.points[0][0])))

    return '{n} levels in order'.format(n=count)


def test_connectors_keep_their_place():
    """Connectors use a different axis order from points in the file, so
    they are the easy thing to remap by mistake."""
    body = MINIMAL + 'CONNECTORS 2\n\t10 20 30\n\t-5 0 7\n'
    source, exported = roundTrip('connectors', body)
    check(exported[1][0].connectors == [(10.0, 20.0, 30.0), (-5.0, 0.0, 7.0)],
          'connectors came back as ' + str(exported[1][0].connectors))
    return '2 connectors'


def test_shadow_polygons_wind_like_level_polygons():
    """The two were wound opposite ways inside one file, so a shadow mesh
    faced the other way to the level it belongs to."""
    body = MINIMAL + ('SHADOWPOINTS 3\n\t0 0 0\n\t100 0 0\n\t0 100 0\n'
                      'SHADOWPOLYGONS 1\n\t0 3 0 1 2\n')
    path = writeFile('shadow.pie', body)
    emptyScene()
    importPie(path)

    level = [o for o in bpy.data.objects
             if o.pie_object_prop.pieType == 'LEVEL'][0]
    shadow = [o for o in bpy.data.objects
              if o.pie_object_prop.pieType == 'SHADOW'][0]

    a = tuple(level.data.polygons[0].normal)
    b = tuple(shadow.data.polygons[0].normal)
    dot = sum(x * y for x, y in zip(a, b))

    check(dot > 0.99,
          'the shadow face points the other way to the level face')
    return 'same winding in Blender'


# ------------------------------------------------------------------- normals ---

def test_exported_normals_point_outward():
    """The axis map from Blender to the file is a mirror, so a normal
    written without matching the polygon winding comes out inward and the
    model is lit from inside."""
    emptyScene()
    makeModel('sphere', 'uv_sphere', segments=12, ring_count=8)
    _, levels = readPie(exportPie())
    level = levels[0]

    check(level.declaredNormals == level.declaredPolygons,
          'normals do not match the polygon count')

    total = 0
    outward = 0

    for idx, corners in zip(level.polys, level.normals):
        surface = faceNormal(level.points, idx)

        if surface is None:
            continue

        for corner in corners:
            length = math.sqrt(sum(c * c for c in corner))

            if length < 1e-6:
                continue

            total += 1

            if sum(a * b for a, b in zip(corner, surface)) / length > 0:
                outward += 1

    check(total and outward == total,
          '{n} of {t} corner normals point inward'
          .format(n=total - outward, t=total))

    return '{t} corners outward'.format(t=total)


def test_normals_follow_the_source():
    """Whether a level has normals decides which branch the game shades it
    through, so adding them to a model baked for the other one breaks it."""
    source, exported = roundTrip('nonormals', MINIMAL)
    check(exported[1][0].declaredNormals == 0,
          'a level with no normals gained some')

    emptyScene()
    makeModel('fresh')
    _, levels = readPie(exportPie())
    check(levels[0].declaredNormals == levels[0].declaredPolygons,
          'a mesh built in Blender did not get normals')

    return 'kept off on import, on for new meshes'


def test_normals_round_trip():
    """The block holds the artist's shading, and it used to be parsed and
    then dropped."""
    body = MINIMAL.replace(
        'POLYGONS 1',
        'NORMALS 1\n\t0 0 1 0 0 1 0 0 1\nPOLYGONS 1'
    )
    source, exported = roundTrip('withnormals', body)

    check(exported[1][0].declaredNormals == 1, 'the normals were lost')

    worst = 0.0

    for a, b in zip(source[1][0].normals[0], exported[1][0].normals[0]):
        dot = sum(x * y for x, y in zip(a, b))
        worst = max(worst, math.degrees(
            math.acos(max(-1.0, min(1.0, dot)))
        ))

    check(worst < 1.0,
          'normals moved by {w:.2f} degrees'.format(w=worst))

    return 'within {w:.3f} degrees'.format(w=worst)


# ---------------------------------------------------------------- validation ---

def test_polygon_count_limit():
    """The game builds a 16 bit index buffer and refuses a level past
    8192 polygons rather than drawing it."""
    emptyScene()
    makeModel('big', 'ico_sphere', subdivisions=6)
    exportPie()

    check(ADDON.exporter.errors, 'an oversized level was not reported')
    check('8192' in ADDON.exporter.errors[0],
          'the report does not name the limit: ' + ADDON.exporter.errors[0])

    emptyScene()
    makeModel('small', 'ico_sphere', subdivisions=4)
    exportPie()
    check(not ADDON.exporter.errors,
          'a level within the limit was reported: '
          + str(ADDON.exporter.errors))

    return 'over and under 8192'


def test_texture_name_characters():
    """The game resolves a page by name, and cannot find one holding a
    space or a path."""
    for name, valid in (('page-34-buildings.png', True),
                        ('my texture.png', False),
                        ('texpages/page-34.png', False)):
        emptyScene()
        root = bpy.data.objects[makeModel('named').parent.name]
        texMap = root.pie_tex_maps.add()
        texMap.name = name
        texMap['slot'] = 0
        texMap['tileset'] = 0
        exportPie()

        check(bool(ADDON.exporter.errors) != valid,
              '{n} should be {v}'.format(n=name,
                                         v='accepted' if valid else 'refused'))

    return '3 names'


def test_empty_level_writes_its_directives():
    """The game expects both directives on every level and ships
    placeholder models carrying zero of each."""
    emptyScene()
    mesh = bpy.data.meshes.new('empty Level1')
    ob = bpy.data.objects.new('empty Level1', mesh)
    bpy.context.collection.objects.link(ob)
    bpy.ops.object.select_all(action='DESELECT')
    ob.select_set(True)
    bpy.context.view_layer.objects.active = ob
    bpy.ops.pie.make_model(name='empty', applyTransforms=True,
                           readMaterials=False)

    _, levels = readPie(exportPie())

    check(levels[0].declaredPoints == 0, 'POINTS was not written')
    check(levels[0].declaredPolygons == 0, 'POLYGONS was not written')
    check(not ADDON.exporter.errors,
          'an empty level was treated as an error')

    return 'POINTS 0 and POLYGONS 0'


# --------------------------------------------------------------------- model ---

def test_object_transform_is_baked_in():
    """A level's placement in the file is its geometry, and the exporter
    reads mesh coordinates without looking at the object transform."""
    emptyScene()
    bpy.ops.mesh.primitive_cube_add(size=2.0)
    ob = bpy.context.object
    ob.location = (1.0, 0.0, 0.0)
    bpy.ops.object.select_all(action='DESELECT')
    ob.select_set(True)
    bpy.context.view_layer.objects.active = ob
    bpy.ops.pie.make_model(name='moved', applyTransforms=True,
                           readMaterials=False)

    _, levels = readPie(exportPie())
    xs = [p[0] for p in levels[0].points]

    check(round(min(xs)) == -100 + 100 and round(max(xs)) == 100 + 100,
          'the move was not applied, x runs {a} to {b}'
          .format(a=round(min(xs)), b=round(max(xs))))

    return 'translation applied'


def test_mirrored_object_keeps_faces_outward():
    """A mirrored transform reverses which side of a face is the front, so
    baking it in without reversing the winding turns the model inside
    out."""
    emptyScene()
    bpy.ops.mesh.primitive_cube_add(size=2.0)
    ob = bpy.context.object
    ob.scale = (-1.0, 1.0, 1.0)
    bpy.ops.object.select_all(action='DESELECT')
    ob.select_set(True)
    bpy.context.view_layer.objects.active = ob
    bpy.ops.pie.make_model(name='mirrored', applyTransforms=True,
                           readMaterials=False)

    _, levels = readPie(exportPie())
    level = levels[0]
    outward = 0

    for idx in level.polys:
        normal = faceNormal(level.points, idx)

        if normal is None:
            continue

        centre = [sum(level.points[i][k] for i in idx) / 3.0
                  for k in range(3)]

        if sum(a * b for a, b in zip(normal, centre)) > 0:
            outward += 1

    check(outward == len(level.polys),
          '{n} of {t} faces point inward'
          .format(n=len(level.polys) - outward, t=len(level.polys)))

    return '{t} faces outward'.format(t=len(level.polys))


def test_meshes_already_in_a_model_are_refused():
    """Wrapping a level a second time would give it two roots."""
    emptyScene()
    makeModel('once')
    level = [o for o in bpy.data.objects
             if o.pie_object_prop.pieType == 'LEVEL'][0]
    bpy.ops.object.select_all(action='DESELECT')
    level.select_set(True)
    bpy.context.view_layer.objects.active = level

    try:
        bpy.ops.pie.make_model(name='twice', applyTransforms=True,
                               readMaterials=False)
    except RuntimeError:
        return 'refused'

    raise AssertionError('a level was wrapped a second time')


def test_point_index_range_checked():
    """from_pydata takes an index past the end of the points and builds a
    broken mesh from it, where the game refuses the file."""
    body = MINIMAL.replace('\t200 3 0 1 2', '\t200 3 0 1 9')
    path = writeFile('badindex.pie', body)
    emptyScene()

    try:
        importPie(path)
    except ValueError as err:
        check('9' in str(err), 'error does not name the index: ' + str(err))
        return 'index past the points rejected'

    raise AssertionError('a polygon indexing a missing point was accepted')


def test_unexpected_failure_is_reported():
    """An error the add-on did not expect used to leave the operator, and
    the user with a traceback and half a scene."""
    original = ADDON.importer.pie_generateBlenderObjects

    def explode(*args, **kwargs):
        raise TypeError('a failure nothing is looking for')

    emptyScene()
    writeFile('boom.pie', MINIMAL)
    bpy.context.scene.pie_import_prop.rootDir = outDir() + os.sep
    bpy.context.scene.pie_import_prop.pieFile = 'boom.pie'

    ADDON.importer.pie_generateBlenderObjects = explode

    # Blender turns a reported error into RuntimeError for a caller, so
    # that is what a handled failure looks like from here, and the
    # original type escaping is what it used to look like
    try:
        result = bpy.ops.pie.import_quick()
        raised = None
    except TypeError as err:
        raise AssertionError(
            'the failure left the operator unhandled: {e}'.format(e=err)
        )
    except RuntimeError as err:
        result = None
        raised = str(err)
    finally:
        ADDON.importer.pie_generateBlenderObjects = original

    check(raised is not None,
          'the operator returned {r} instead of reporting'.format(r=result))
    check('TypeError' in raised,
          'the report does not name the kind of failure: ' + raised)
    check('a failure nothing is looking for' in raised,
          'the report does not carry the message: ' + raised)

    return 'converted into a reported error'


def test_tcmask_name_derived_from_the_texture():
    """A version 2 or 3 model sets the team colour flag and leaves the
    game to work the mask name out, which 226 of the base game's models
    do, so a preview without it shows no team colour at all."""
    derive = ADDON.pie_material.deriveTcmaskName

    for texture, expected in (
        ('page-16-droid-drives.png', 'page-16_tcmask.png'),
        ('page-110-lab-hq_nex.png', 'page-110_tcmask.png'),
        # the game leaves a name it does not recognise alone and still
        # appends the extension, so a preview looks for the same file
        ('helirotor.png', 'helirotor.png.png'),
    ):
        check(derive(texture) == expected,
              '{t} gave {g}, expected {e}'.format(
                  t=texture, g=derive(texture), e=expected))

    return '3 names'


def test_texture_directories_searched_in_order():
    """The game takes an overrides folder ahead of the shipped one, so the
    order the folders are given in has to be the order they are tried."""
    first = os.path.join(outDir(), 'first')
    second = os.path.join(outDir(), 'second')
    os.makedirs(first, exist_ok=True)
    os.makedirs(second, exist_ok=True)

    for directory in (first, second):
        with open(os.path.join(directory, 'shared.png'), 'wb') as fh:
            fh.write(b'')

    with open(os.path.join(second, 'only-in-second.png'), 'wb') as fh:
        fh.write(b'')

    model = writeFile('searched.pie', MINIMAL)
    dirs = ADDON.pie_material.findTextureDirs(model, [first, second])

    check(dirs[0] == first and dirs[1] == second,
          'the configured folders came back as ' + str(dirs[:2]))
    check(dirs[-1] == outDir(),
          "the model's own folder is not searched last")

    missing = []
    ADDON.pie_material.loadTexture('shared.png', dirs, 'TEXTURE', missing)
    ADDON.pie_material.loadTexture('only-in-second.png', dirs, 'TEXTURE',
                                   missing)
    ADDON.pie_material.loadTexture('nowhere.png', dirs, 'TEXTURE', missing)

    check(missing == ['nowhere.png'],
          'the wrong textures were reported missing: ' + str(missing))

    return '{n} folder(s) searched'.format(n=len(dirs))


def test_changing_version_keeps_the_textures():
    """The two versions hold texture maps in different fields, so writing
    a model out as the other one used to leave it with none at all, which
    the game refuses to load."""
    source = writeFile('upgrade.pie', MINIMAL)
    emptyScene()
    importPie(source)

    root = [ob for ob in bpy.data.objects
            if ob.pie_object_prop.pieType == 'ROOT'][0]
    root.pie_object_prop.pieVersion = '4'

    directives, _ = readPie(exportPie('upgrade'))
    textures = [d for d in directives if d[0] == 'TEXTURE']

    check(textures and textures[0][2] == 'page-1-test.png',
          'the texture was lost on the way to version 4: '
          + str(directives))

    # and back the other way, from the list to the older fields
    emptyScene()
    importPie(source)
    root = [ob for ob in bpy.data.objects
            if ob.pie_object_prop.pieType == 'ROOT'][0]
    root.pie_object_prop.pieVersion = '4'
    fourth = exportPie('upgrade')

    emptyScene()
    importPie(fourth)
    root = [ob for ob in bpy.data.objects
            if ob.pie_object_prop.pieType == 'ROOT'][0]
    root.pie_object_prop.pieVersion = '3'

    directives, _ = readPie(exportPie('upgrade'))
    textures = [d for d in directives if d[0] == 'TEXTURE']

    check(textures and textures[0][2] == 'page-1-test.png',
          'the texture was lost on the way back to version 3: '
          + str(directives))

    return 'carried both ways'


def test_team_mask_named_only_when_upgrading():
    """The game works the mask name out for any version, so writing it
    into a model whose version has not changed would alter a file which
    was already right."""
    body = MINIMAL.replace('TYPE 200', 'TYPE 10200')

    # unchanged version, nothing added
    source, exported = roundTrip('flagged', body)
    check(not [d for d in exported[0] if d[0] == 'TCMASK'],
          'a mask was named on a plain round trip')

    # version changed, the name the game would have used is written
    emptyScene()
    importPie(writeFile('flagged.pie', body))
    root = [ob for ob in bpy.data.objects
            if ob.pie_object_prop.pieType == 'ROOT'][0]
    root.pie_object_prop.pieVersion = '4'

    directives, _ = readPie(exportPie('flagged'))
    masks = [d for d in directives if d[0] == 'TCMASK']

    check(masks and masks[0][2] == 'page-1_tcmask.png',
          'the mask name was not written on upgrade: ' + str(directives))

    return 'only on a version change'


def test_animation_read_from_the_bound_slot():
    """From Blender 4.4 one action can animate several objects, each in
    its own slot, and the flat list on the action only reaches the first,
    so a model bound to any other slot exported the wrong animation."""
    emptyScene()
    first = bpy.data.objects.new('first', None)
    second = bpy.data.objects.new('second', None)
    bpy.context.collection.objects.link(first)
    bpy.context.collection.objects.link(second)

    action = bpy.data.actions.new('shared')

    first.animation_data_create()
    first.animation_data.action = action
    action.fcurves.new('location', index=0).keyframe_points.insert(0, 1.0)

    if getattr(action, 'slots', None) is None:
        raise Skip('this Blender has no action slots')

    second.animation_data_create()
    second.animation_data.action = action
    slot = action.slots.new(id_type='OBJECT', name='second')
    second.animation_data.action_slot = slot
    channels = action.layers[0].strips[0].channelbag(slot, ensure=True)
    channels.fcurves.new('location', index=1).keyframe_points.insert(0, 2.0)

    flat = [f.array_index for f in action.fcurves]
    bound = [f.array_index
             for f in ADDON.shared.getActionCurves(second.animation_data)]

    check(flat == [0],
          'the flat list changed shape, this test needs rewriting: '
          + str(flat))
    check(bound == [1],
          'the second slot gave {b} instead of its own curve'
          .format(b=bound))

    return 'the right slot of 2'


def test_action_slot_bound_and_named():
    """From Blender 4.4 an action keeps its curves in a slot, and one is
    only made once a curve exists. Assigning the action before that left
    the object bound to nothing, and an unbound object does not animate,
    which is every model with a single animated level."""
    emptyScene()
    importPie(writeFile('slotname.pie', MINIMAL + (
        'ANIMOBJECT 100 0 2\n'
        '\t0 0 0 0 0 0 0 1 1 1\n'
        '\t1 100 0 0 0 0 0 1 1 1\n'
    )))

    root = [ob for ob in bpy.data.objects
            if ob.pie_object_prop.pieType == 'ROOT'][0]
    slot = getattr(root.animation_data, 'action_slot', None)

    if slot is None:
        raise Skip('this Blender has no action slots')

    check(slot.name_display == 'slotname',
          'the slot is called {n}'.format(n=slot.name_display))

    bone = root.pose.bones[0]
    seen = []

    for frame in (0, 1):
        bpy.context.scene.frame_set(frame)
        seen.append(tuple(round(c, 4) for c in bone.location))

    check(len(set(seen)) > 1,
          'the bone does not move, so the action is not reaching it: '
          + str(seen))

    return slot.identifier


def test_shared_action_is_not_removed():
    """Removing an action takes every slot in it, so re-importing a model
    would take another object's animation with it."""
    emptyScene()
    source = writeFile('anim.pie', MINIMAL + (
        'ANIMOBJECT 100 0 2\n'
        '\t0 0 0 0 0 0 0 1 1 1\n'
        '\t1 100 0 0 0 0 0 1 1 1\n'
    ))
    importPie(source)

    root = [ob for ob in bpy.data.objects
            if ob.pie_object_prop.pieType == 'ROOT'][0]
    action = root.animation_data.action
    check(action is not None, 'the model imported without an action')

    # something else takes it over as well
    other = bpy.data.objects.new('other', None)
    bpy.context.collection.objects.link(other)
    other.animation_data_create()
    other.animation_data.action = action

    importPie(source)

    check(other.animation_data.action is not None,
          "re-importing took the other object's action away")

    return 'kept'


CONNECTED = """PIE 3
TYPE 200
TEXTURE 0 page-1-test.png 0 0
LEVELS 2
LEVEL 1
POINTS 3
\t0 0 0
\t100 0 0
\t0 100 0
POLYGONS 1
\t200 3 0 1 2 0 0 1 0 0 1
CONNECTORS 2
\t10 20 30
\t-5 0 7
LEVEL 2
POINTS 3
\t0 0 0
\t100 0 0
\t0 100 0
POLYGONS 1
\t200 3 0 1 2 0 0 1 0 0 1
CONNECTORS 1
\t1 2 3
"""


def test_connectors_imported_from_another_model():
    """The game reaches connectors by index and what each one means is
    fixed, so they have to arrive on the matching level and in order."""
    emptyScene()
    importPie(writeFile('plain2.pie', CONNECTED.replace(
        'CONNECTORS 2\n\t10 20 30\n\t-5 0 7\n', ''
    ).replace('CONNECTORS 1\n\t1 2 3\n', '')))

    root = [ob for ob in bpy.data.objects
            if ob.pie_object_prop.pieType == 'ROOT'][0]
    bpy.context.view_layer.objects.active = root

    source = writeFile('donor.pie', CONNECTED)
    bpy.ops.pie.import_connectors(filepath=source, replace=True)

    _, levels = readPie(exportPie('plain2'))

    check(levels[0].connectors == [(10.0, 20.0, 30.0), (-5.0, 0.0, 7.0)],
          'level 1 came out with ' + str(levels[0].connectors))
    check(levels[1].connectors == [(1.0, 2.0, 3.0)],
          'level 2 came out with ' + str(levels[1].connectors))

    return '3 across 2 levels'


def test_existing_connectors_kept_unless_replacing():
    """Replacing is destructive and the order carries the meaning, so a
    level which already has some is left alone by default."""
    emptyScene()
    importPie(writeFile('hasconn.pie', CONNECTED))

    root = [ob for ob in bpy.data.objects
            if ob.pie_object_prop.pieType == 'ROOT'][0]
    bpy.context.view_layer.objects.active = root

    other = writeFile('other.pie', CONNECTED.replace(
        '\t10 20 30', '\t99 99 99'
    ))
    bpy.ops.pie.import_connectors(filepath=other, replace=False)

    _, levels = readPie(exportPie('hasconn'))
    check(levels[0].connectors[0] == (10.0, 20.0, 30.0),
          'the existing connectors were overwritten: '
          + str(levels[0].connectors))

    bpy.ops.pie.import_connectors(filepath=other, replace=True)
    _, levels = readPie(exportPie('hasconn'))
    check(levels[0].connectors[0] == (99.0, 99.0, 99.0),
          'replacing did not take: ' + str(levels[0].connectors))

    return 'kept, then replaced'


def test_operators_can_be_called_from_a_script():
    """An operator which only defines invoke needs an event, so it cannot
    be reached from a script or a headless session at all, and cannot be
    tested either."""
    missing = []
    unregistered = []

    for name in dir(ADDON):
        value = getattr(ADDON, name)

        if not isinstance(value, type):
            continue

        if not issubclass(value, bpy.types.Operator):
            continue

        if value is bpy.types.Operator:
            continue

        if 'execute' not in vars(value):
            missing.append(name)

        options = getattr(value, 'bl_options', set())

        if 'UNDO' not in options:
            unregistered.append(name)

    check(not missing,
          'these can only be reached with an event: ' + ', '.join(missing))
    check(not unregistered,
          'these change data without being undoable: '
          + ', '.join(unregistered))

    return 'all reachable and undoable'


# ---------------------------------------------------------------- packaging ---

def test_extension_manifest_is_valid():
    """An add-on with a manifest Blender will not read installs as
    nothing at all on 4.2 and later."""
    import subprocess

    cli = os.path.join(bpy.utils.system_resource('SCRIPTS'), 'addons_core',
                       'bl_pkg', 'cli', 'blender_ext.py')

    if not os.path.isfile(cli):
        raise Skip('this Blender has no extension tooling')

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    if not os.path.isfile(os.path.join(root, 'blender_manifest.toml')):
        raise Skip('no manifest to check')

    result = subprocess.run([sys.executable, cli, 'validate', root],
                            capture_output=True, text=True)

    check(result.returncode == 0,
          'the manifest was rejected: '
          + (result.stdout + result.stderr).strip())

    return 'accepted by Blender'


# -------------------------------------------------------------------- corpus ---

def test_corpus_round_trip():
    """Every model in a folder, imported and exported and compared."""
    if not CORPUS:
        raise Skip('pass --corpus to run this')

    files = []

    for dirpath, dirnames, names in os.walk(CORPUS):
        dirnames[:] = [d for d in dirnames if d != '.git']
        files += [os.path.join(dirpath, n) for n in sorted(names)
                  if n.lower().endswith('.pie')]

    check(files, 'no .pie files under ' + CORPUS)

    problems = []

    for path in sorted(files):
        emptyScene()

        try:
            importPie(path)
            written = exportPie(
                os.path.splitext(os.path.basename(path))[0]
            )
        except Exception as err:                            # noqa: BLE001
            problems.append('{f}: {e}'.format(
                f=os.path.basename(path), e=err))
            continue

        source, exported = readPie(path), readPie(written)

        if len(source[1]) != len(exported[1]):
            problems.append('{f}: {a} levels became {b}'.format(
                f=os.path.basename(path),
                a=len(source[1]), b=len(exported[1])))
            continue

        for ii, (a, b) in enumerate(zip(source[1], exported[1]), start=1):
            if len(a.polys) != len(b.polys):
                problems.append('{f} level {i}: {x} polygons became {y}'
                                .format(f=os.path.basename(path), i=ii,
                                        x=len(a.polys), y=len(b.polys)))
            elif a.connectors != b.connectors:
                problems.append('{f} level {i}: connectors moved'
                                .format(f=os.path.basename(path), i=ii))
            elif a.declaredNormals != b.declaredNormals:
                problems.append('{f} level {i}: {x} normals became {y}'
                                .format(f=os.path.basename(path), i=ii,
                                        x=a.declaredNormals,
                                        y=b.declaredNormals))

    check(not problems,
          '{n} problem(s), first few:\n        '.format(n=len(problems))
          + '\n        '.join(problems[:5]))

    return '{n} model(s)'.format(n=len(files))
