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

"""Materials approximating how the game shades a .pie model.

The game's own values, for reference:

- sun direction (225, -600, 450), used as -normalize(sun)
- emissive 0, ambient 0.5, diffuse 1, specular 1
- specular shininess 0.33
- a model with a specular map takes the diffuse term, one without does not
  and doubles its ambient instead
"""

import bpy
import os

# The sun direction the game ships, pointing towards the light, with the
# same axis swap the geometry uses.
WZ_SUN = (-0.28735, -0.57470, 0.76627)

WZ_AMBIENT = 0.5
WZ_DIFFUSE = 1.0
WZ_SPECULAR = 1.0
WZ_SHININESS = 0.33

# Slot order is the order the game samples them in
SLOTS = ('TEXTURE', 'TCMASK', 'NORMALMAP', 'SPECULARMAP')

MATERIAL_KEY = 'pie_material_key'


def declaredMaps(material):
    """Texture names a material was built from, by .pie slot."""
    maps = {}

    for slot in SLOTS:
        name = material.get('pie_' + slot.lower(), '')

        if name:
            maps[slot] = name

    return maps


# ------------------------------------------------------------- textures ---

def deriveTcmaskName(texture):
    """The team mask name the game falls back to, from the texture's.

    A version 2 or 3 model sets the team colour flag rather than naming a
    mask, and the game builds the name from "page-" and the digits after
    it (`pie_MakeTexPageTCMaskName`). The extension is always .png, and a
    name which does not start with "page-" keeps all of itself, which is
    reproduced here so that a preview looks for the file the game will.
    """
    result = texture

    if texture.startswith('page-'):
        end = 5

        while end < len(texture) - 1 and texture[end].isdigit():
            end += 1

        result = texture[:end] + '_tcmask'

    return result + '.png'


def findTextureDirs(piePath, configured):
    """Where to look for a model's texture pages, in order.

    A .pie names its textures without a path and the game resolves them
    under texpages, taking an overrides folder ahead of the shipped one.
    The configured folders come first for the same reason, then the
    texpages folder at or above the model, then the model's own folder.
    """
    found = []

    for path in configured or ():
        path = bpy.path.abspath(path)

        if path and os.path.isdir(path) and path not in found:
            found.append(path)

    directory = os.path.dirname(os.path.abspath(piePath))

    while True:
        candidate = os.path.join(directory, 'texpages')

        if os.path.isdir(candidate):
            if candidate not in found:
                found.append(candidate)
            break

        parent = os.path.dirname(directory)

        if parent == directory:
            break

        directory = parent

    own = os.path.dirname(os.path.abspath(piePath))

    if own not in found:
        found.append(own)

    return found


def loadTexture(name, texDirs, slot, missing):
    """Return an image for one texture name, loading it at most once."""
    path = None

    for directory in texDirs or ():
        candidate = os.path.join(directory, name)

        if os.path.isfile(candidate):
            path = candidate
            break

    if path is not None:
        image = bpy.data.images.load(path, check_existing=True)
    else:
        missing.append(name)
        image = bpy.data.images.get(name)

        if image is None:
            # keep the name and a path so that pointing Blender at the
            # right folder later is enough to fix it
            image = bpy.data.images.new(name, 8, 8)
            image.source = 'FILE'
            image.filepath = os.path.join(
                texDirs[0] if texDirs else '', name
            )

    if slot != 'TEXTURE':
        image.colorspace_settings.name = 'Non-Color'

    return image


def resolveTexMaps(rootMaps, levelMaps, tileset='0'):
    """Texture names for one level, with the level overriding the root."""
    maps = {}

    for name, mapTileset, slot in list(rootMaps) + list(levelMaps):
        if mapTileset != tileset or slot not in SLOTS:
            continue

        maps[slot] = name

    return maps


# ---------------------------------------------------------------- nodes ---

def newNode(tree, *idnames):
    """Add the first node type this Blender version knows about."""
    for idname in idnames:
        try:
            return tree.nodes.new(idname)
        except RuntimeError:
            continue

    raise RuntimeError('no node type available from ' + ', '.join(idnames))


def findInput(node, *names):
    """Return the first input socket present under any of these names."""
    for name in names:
        if name in node.inputs:
            return node.inputs[name]

    return None


def imageNode(tree, image, x, y):
    node = tree.nodes.new('ShaderNodeTexImage')
    node.image = image
    node.location = (x, y)
    node.label = image.name
    return node


def mathNode(tree, operation, x, y, *values):
    node = tree.nodes.new('ShaderNodeMath')
    node.operation = operation
    node.location = (x, y)

    for ii, value in enumerate(values):
        if value is not None:
            node.inputs[ii].default_value = value

    return node


def vectorMathNode(tree, operation, x, y):
    node = tree.nodes.new('ShaderNodeVectorMath')
    node.operation = operation
    node.location = (x, y)
    return node


def separateColorNode(tree, x, y):
    node = newNode(tree, 'ShaderNodeSeparateColor', 'ShaderNodeSeparateRGB')
    node.location = (x, y)
    return node


def buildNormal(tree, image, tangentSpace, x, y):
    """Return a socket carrying the surface normal in world space.

    A level with normals is read by the game through the tangent-space
    branch, and one without through the object-space branch, where the
    sampled pixel is decoded as .xzy and then yawed by 180 degrees. With
    the axis swap the geometry already uses, that comes out as red and
    green negated and blue kept.
    """
    node = imageNode(tree, image, x, y)

    if tangentSpace:
        normalMap = tree.nodes.new('ShaderNodeNormalMap')
        normalMap.location = (x + 300, y)
        tree.links.new(normalMap.inputs['Color'], node.outputs['Color'])
        return normalMap.outputs['Normal']

    separate = separateColorNode(tree, x + 300, y)
    tree.links.new(separate.inputs[0], node.outputs['Color'])

    combine = tree.nodes.new('ShaderNodeCombineXYZ')
    combine.location = (x + 660, y)

    for ii, scale in enumerate((-2.0, -2.0, 2.0)):
        decode = mathNode(tree, 'MULTIPLY_ADD', x + 480, y - ii * 160,
                          None, scale, -1.0 if scale > 0 else 1.0)
        tree.links.new(decode.inputs[0], separate.outputs[ii])
        tree.links.new(combine.inputs[ii], decode.outputs['Value'])

    transform = tree.nodes.new('ShaderNodeVectorTransform')
    transform.location = (x + 840, y)
    transform.vector_type = 'NORMAL'
    transform.convert_from = 'OBJECT'
    transform.convert_to = 'WORLD'
    tree.links.new(transform.inputs['Vector'], combine.outputs['Vector'])

    return transform.outputs['Vector']


def buildTeamMask(tree, image, teamColour, x, y):
    """Return a socket holding (teamcolour - 0.5) * mask, ready to add."""
    node = imageNode(tree, image, x, y)

    separate = separateColorNode(tree, x + 300, y)
    tree.links.new(separate.inputs[0], node.outputs['Color'])

    tint = tree.nodes.new('ShaderNodeCombineXYZ')
    tint.location = (x + 300, y - 300)

    for ii in range(3):
        tint.inputs[ii].default_value = teamColour[ii] - 0.5

    scale = vectorMathNode(tree, 'SCALE', x + 480, y - 300)
    tree.links.new(scale.inputs[0], tint.outputs['Vector'])
    tree.links.new(scale.inputs['Scale'], separate.outputs[0])

    return scale.outputs['Vector']


# ------------------------------------------------------------ materials ---

def buildPrincipled(tree, images, tangentSpace, teamColour):
    """Wire the maps into a Principled BSDF."""
    output = tree.nodes.new('ShaderNodeOutputMaterial')
    output.location = (900, 0)

    shader = tree.nodes.new('ShaderNodeBsdfPrincipled')
    shader.location = (520, 0)
    tree.links.new(output.inputs['Surface'], shader.outputs['BSDF'])

    roughness = findInput(shader, 'Roughness')

    if roughness:
        roughness.default_value = 0.4

    if 'TEXTURE' in images:
        base = imageNode(tree, images['TEXTURE'], -900, 300)
        colour = base.outputs['Color']

        if 'TCMASK' in images:
            tint = buildTeamMask(tree, images['TCMASK'], teamColour,
                                 -900, -100)
            add = vectorMathNode(tree, 'ADD', 260, 300)
            tree.links.new(add.inputs[0], colour)
            tree.links.new(add.inputs[1], tint)
            colour = add.outputs['Vector']

        tree.links.new(shader.inputs['Base Color'], colour)
        tree.links.new(shader.inputs['Alpha'], base.outputs['Alpha'])

    if 'NORMALMAP' in images:
        normal = buildNormal(tree, images['NORMALMAP'], tangentSpace,
                             -900, -500)
        tree.links.new(shader.inputs['Normal'], normal)

    if 'SPECULARMAP' in images:
        spec = imageNode(tree, images['SPECULARMAP'], -900, -900)
        separate = separateColorNode(tree, -600, -900)
        tree.links.new(separate.inputs[0], spec.outputs['Color'])

        level = findInput(shader, 'Specular IOR Level', 'Specular')

        if level:
            tree.links.new(level, separate.outputs[0])


def buildWzShader(tree, images, tangentSpace, teamColour):
    """Reproduce the game's own lighting for one model, as emission.

    Driving an emission shader keeps the result independent of the lights
    in the Blender scene, which is the point: it shows what the game will
    show rather than what this scene would.
    """
    output = tree.nodes.new('ShaderNodeOutputMaterial')
    output.location = (1500, 0)

    hasSpecular = 'SPECULARMAP' in images

    if 'TEXTURE' in images:
        base = imageNode(tree, images['TEXTURE'], -900, 300)
        diffuseMap = base.outputs['Color']
        alpha = base.outputs['Alpha']
    else:
        grey = tree.nodes.new('ShaderNodeRGB')
        grey.location = (-900, 300)
        grey.outputs[0].default_value = (0.8, 0.8, 0.8, 1.0)
        diffuseMap = grey.outputs[0]
        alpha = None

    if 'NORMALMAP' in images:
        normal = buildNormal(tree, images['NORMALMAP'], tangentSpace,
                             -900, -500)
    else:
        geometry = tree.nodes.new('ShaderNodeNewGeometry')
        geometry.location = (-900, -500)
        normal = geometry.outputs['Normal']

    sun = tree.nodes.new('ShaderNodeCombineXYZ')
    sun.location = (100, -700)

    for ii in range(3):
        sun.inputs[ii].default_value = WZ_SUN[ii]

    sun.label = 'Sun direction'

    lambertDot = vectorMathNode(tree, 'DOT_PRODUCT', 300, -500)
    tree.links.new(lambertDot.inputs[0], normal)
    tree.links.new(lambertDot.inputs[1], sun.outputs['Vector'])

    lambert = mathNode(tree, 'MAXIMUM', 480, -500, None, 0.0)
    tree.links.new(lambert.inputs[0], lambertDot.outputs['Value'])

    # ambient, doubled for a model the game treats as classic
    ambient = vectorMathNode(tree, 'SCALE', 700, 300)
    tree.links.new(ambient.inputs[0], diffuseMap)
    ambient.inputs['Scale'].default_value = (
        WZ_AMBIENT if hasSpecular else WZ_AMBIENT * 2.0
    )

    light = ambient.outputs['Vector']

    if hasSpecular:
        diffuse = vectorMathNode(tree, 'SCALE', 700, 100)
        tree.links.new(diffuse.inputs[0], diffuseMap)
        tree.links.new(diffuse.inputs['Scale'], lambert.outputs['Value'])

        addDiffuse = vectorMathNode(tree, 'ADD', 900, 200)
        tree.links.new(addDiffuse.inputs[0], light)
        tree.links.new(addDiffuse.inputs[1], diffuse.outputs['Vector'])
        light = addDiffuse.outputs['Vector']

        specular = buildSpecular(tree, images['SPECULARMAP'], normal,
                                 sun.outputs['Vector'], lambert)

        addSpecular = vectorMathNode(tree, 'ADD', 1100, 100)
        tree.links.new(addSpecular.inputs[0], light)
        tree.links.new(addSpecular.inputs[1], specular)
        light = addSpecular.outputs['Vector']

    if 'TCMASK' in images:
        tint = buildTeamMask(tree, images['TCMASK'], teamColour, -900, -100)
        addTint = vectorMathNode(tree, 'ADD', 1200, 300)
        tree.links.new(addTint.inputs[0], light)
        tree.links.new(addTint.inputs[1], tint)
        light = addTint.outputs['Vector']

    emission = tree.nodes.new('ShaderNodeEmission')
    emission.location = (1300, 0)
    tree.links.new(emission.inputs['Color'], light)

    surface = emission.outputs['Emission']

    if alpha is not None:
        transparent = tree.nodes.new('ShaderNodeBsdfTransparent')
        transparent.location = (1300, -200)

        mix = tree.nodes.new('ShaderNodeMixShader')
        mix.location = (1400, 0)
        tree.links.new(mix.inputs[0], alpha)
        tree.links.new(mix.inputs[1], transparent.outputs['BSDF'])
        tree.links.new(mix.inputs[2], surface)
        surface = mix.outputs['Shader']

    tree.links.new(output.inputs['Surface'], surface)


def buildSpecular(tree, image, normal, sunSocket, lambert):
    """Gaussian specular term, following the game's shader."""
    view = tree.nodes.new('ShaderNodeNewGeometry')
    view.location = (100, -900)

    half = vectorMathNode(tree, 'ADD', 300, -900)
    tree.links.new(half.inputs[0], sunSocket)
    tree.links.new(half.inputs[1], view.outputs['Incoming'])

    halfNorm = vectorMathNode(tree, 'NORMALIZE', 480, -900)
    tree.links.new(halfNorm.inputs[0], half.outputs['Vector'])

    halfDot = vectorMathNode(tree, 'DOT_PRODUCT', 660, -900)
    tree.links.new(halfDot.inputs[0], halfNorm.outputs['Vector'])
    tree.links.new(halfDot.inputs[1], normal)

    angle = mathNode(tree, 'ARCCOSINE', 840, -900)
    tree.links.new(angle.inputs[0], halfDot.outputs['Value'])

    exponent = mathNode(tree, 'DIVIDE', 1000, -900, None, WZ_SHININESS)
    tree.links.new(exponent.inputs[0], angle.outputs['Value'])

    squared = mathNode(tree, 'MULTIPLY', 1160, -900)
    tree.links.new(squared.inputs[0], exponent.outputs['Value'])
    tree.links.new(squared.inputs[1], exponent.outputs['Value'])

    negated = mathNode(tree, 'MULTIPLY', 1320, -900, None, -1.0)
    tree.links.new(negated.inputs[0], squared.outputs['Value'])

    gaussian = mathNode(tree, 'EXPONENT', 1480, -900)
    tree.links.new(gaussian.inputs[0], negated.outputs['Value'])

    lit = mathNode(tree, 'MULTIPLY', 1640, -900)
    tree.links.new(lit.inputs[0], gaussian.outputs['Value'])
    tree.links.new(lit.inputs[1], lambert.outputs['Value'])

    specMap = imageNode(tree, image, 840, -1300)
    separate = separateColorNode(tree, 1160, -1300)
    tree.links.new(separate.inputs[0], specMap.outputs['Color'])

    strength = mathNode(tree, 'MULTIPLY', 1480, -1300, None, WZ_SPECULAR)
    tree.links.new(strength.inputs[0], separate.outputs[0])

    total = mathNode(tree, 'MULTIPLY', 1640, -1300)
    tree.links.new(total.inputs[0], lit.outputs['Value'])
    tree.links.new(total.inputs[1], strength.outputs['Value'])

    white = tree.nodes.new('ShaderNodeCombineXYZ')
    white.location = (1800, -1300)

    for ii in range(3):
        white.inputs[ii].default_value = 1.0

    scaled = vectorMathNode(tree, 'SCALE', 1800, -900)
    tree.links.new(scaled.inputs[0], white.outputs['Vector'])
    tree.links.new(scaled.inputs['Scale'], total.outputs['Value'])

    return scaled.outputs['Vector']


BUILDERS = {
    'PRINCIPLED': buildPrincipled,
    'WZ': buildWzShader,
}


def getMaterial(maps, texDirs, tangentSpace, shadingModel, teamColour,
                missing):
    """Return a material for one texture set, building it if needed.

    Materials are shared between every level and every model which uses
    the same maps on the same shading path.
    """
    key = '|'.join([shadingModel, '1' if tangentSpace else '0']
                   + [maps.get(slot, '') for slot in SLOTS])

    for material in bpy.data.materials:
        if material.get(MATERIAL_KEY) == key:
            return material

    images = {}

    for slot in SLOTS:
        if slot in maps:
            images[slot] = loadTexture(maps[slot], texDirs, slot, missing)

    name = os.path.splitext(maps.get('TEXTURE', 'PIE Material'))[0]

    if not tangentSpace and 'NORMALMAP' in maps:
        name += ' object space'

    material = bpy.data.materials.new(name)
    material[MATERIAL_KEY] = key

    # the names the model declares, kept on the material so that another
    # format can be given them without guessing from the node tree
    for slot in SLOTS:
        material['pie_' + slot.lower()] = maps.get(slot, '')
    material.use_nodes = True
    material.node_tree.nodes.clear()

    BUILDERS[shadingModel](material.node_tree, images, tangentSpace,
                           teamColour)

    if hasattr(material, 'blend_method'):
        material.blend_method = 'HASHED'

    return material
