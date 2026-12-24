# Methods : IFC Georeferencing Entities

Complete verified entity definitions for the georeferencing mechanism. Every EXPRESS
block and attribute list below is verified against the official buildingSMART
specification (fetched 2026-05-20). Version differences are called out per entity.
Source URLs are listed at the end.

## 1. Legacy site coordinates

### 1.1 IfcSite reference attributes

`IfcSite` carries three optional georeferencing attributes, present in IFC2x3,
IFC4, and IFC4.3 :

| Attribute | Type | Optionality | Definition |
|-----------|------|-------------|------------|
| `RefLatitude` | `IfcCompoundPlaneAngleMeasure` | optional | World latitude at the reference point, relative to WGS84. Positive north of the equator (0 to +90), negative south (0 to -90). |
| `RefLongitude` | `IfcCompoundPlaneAngleMeasure` | optional | World longitude at the reference point, relative to WGS84. Positive east of the zero meridian, negative west. |
| `RefElevation` | `IfcLengthMeasure` | optional | Datum elevation relative to sea level. |

Two further `IfcSite` siting attributes are **deprecated** : `LandTitleNumber`
(use `Pset_LandRegistration.LandTitleID` instead) and `SiteAddress` (use
`Pset_Address` instead). NEVER export either.

The `IfcSite` page states explicitly that the reference attributes are "not meant
to replace precise georeferencing" and are "useful for those use cases that do not
require accurate geospatial information (e.g., sun shading simulations)". They
locate a single point and carry no rotation onto a map grid.

### 1.2 IfcCompoundPlaneAngleMeasure

Verified verbatim :

```
TYPE IfcCompoundPlaneAngleMeasure = LIST [3:4] OF INTEGER;
END_TYPE;
```

- Element 1 : degrees. Element 2 : minutes. Element 3 : seconds. Optional element
  4 : millionths of a second.
- `WHERE` rules : all non-zero components share one sign; `ABS(SELF[2]) < 60`;
  `ABS(SELF[3]) < 60`; `(SIZEOF(SELF) = 3) OR (ABS(SELF[4]) < 1000000)`.

The type exists in every modern IFC version (traced to IFC1.5.1, carried through
IFC2x3, IFC4, IFC4.3).

## 2. IfcMapConversion

A new entity in IFC4. The precise transform from the local engineering CRS into a
projected map CRS.

### 2.1 IFC4.3 definition

```
ENTITY IfcMapConversion
 SUPERTYPE OF (ONEOF (IfcMapConversionScaled))
 SUBTYPE OF (IfcCoordinateOperation);
	Eastings : IfcLengthMeasure;
	Northings : IfcLengthMeasure;
	OrthogonalHeight : IfcLengthMeasure;
	XAxisAbscissa : OPTIONAL IfcReal;
	XAxisOrdinate : OPTIONAL IfcReal;
	Scale : OPTIONAL IfcReal;
 WHERE
	TargetCRSOnlyProjected : 'IFC4X3_DEV.IFCPROJECTEDCRS'
		IN TYPEOF(SELF\IfcCoordinateOperation.TargetCRS);
END_ENTITY;
```

### 2.2 IFC4 baseline definition

```
ENTITY IfcMapConversion
 SUBTYPE OF (IfcCoordinateOperation);
	Eastings : IfcLengthMeasure;
	Northings : IfcLengthMeasure;
	OrthogonalHeight : IfcLengthMeasure;
	XAxisAbscissa : OPTIONAL IfcReal;
	XAxisOrdinate : OPTIONAL IfcReal;
	Scale : OPTIONAL IfcReal;
END_ENTITY;
```

The own attributes are identical between IFC4 and IFC4.3. IFC4.3 adds the
`TargetCRSOnlyProjected` `WHERE` rule and the `IfcMapConversionScaled` subtype; the
IFC4 baseline has neither.

### 2.3 Attribute table

| Attribute | Type | Optionality | Definition |
|-----------|------|-------------|------------|
| `SourceCRS` *(inherited)* | `IfcCoordinateReferenceSystemSelect` | required | The source CRS. In practice the project's `IfcGeometricRepresentationContext` (the local engineering CRS). |
| `TargetCRS` *(inherited)* | `IfcCoordinateReferenceSystem` | required | The target CRS. Constrained by the `WHERE` rule to be an `IfcProjectedCRS`. |
| `Eastings` | `IfcLengthMeasure` | required | Easting of the local origin in the target map CRS. |
| `Northings` | `IfcLengthMeasure` | required | Northing of the local origin in the target map CRS. |
| `OrthogonalHeight` | `IfcLengthMeasure` | required | Height of the local origin relative to the vertical datum. |
| `XAxisAbscissa` | `IfcReal` | optional | Easting component of the local X axis as a 2D direction in the map plane. |
| `XAxisOrdinate` | `IfcReal` | optional | Northing component of the local X axis as a 2D direction in the map plane. |
| `Scale` | `IfcReal` | optional | Uniform scale factor. If omitted, `1.0`. |

### 2.4 Transformation order

The transform from local engineering coordinates to map coordinates is applied in
this exact sequence :

1. **Scale** : scale the three axes by the uniform `Scale` factor.
2. **Rotation** : anti-clockwise rotation about the Z axis by
   `theta = arctan(XAxisOrdinate / XAxisAbscissa)`.
3. **Translation** : translate by `(Eastings, Northings, OrthogonalHeight)`.

A consumer composes the 4x4 matrix as `T * R * S` (translation outermost). If
`XAxisAbscissa` and `XAxisOrdinate` are both omitted, no rotation is applied. If
`Scale` is omitted, the factor is `1.0`.

### 2.5 IfcMapConversionScaled (IFC4.3 only)

A subtype of `IfcMapConversion`, new in IFC4X3_ADD1, for projected CRSs with
direction-dependent scale distortion :

```
ENTITY IfcMapConversionScaled
 SUBTYPE OF (IfcMapConversion);
	FactorX : IfcReal;
	FactorY : IfcReal;
	FactorZ : IfcReal;
END_ENTITY;
```

`FactorX`, `FactorY`, `FactorZ` are three required reals supplying per-axis scale
factors, overlaying the single uniform `IfcMapConversion.Scale`.

## 3. IfcProjectedCRS

A new entity in IFC4. Describes the target projected CRS.

```
ENTITY IfcProjectedCRS
 SUBTYPE OF (IfcCoordinateReferenceSystem);
	VerticalDatum : OPTIONAL IfcIdentifier;
	MapProjection : OPTIONAL IfcIdentifier;
	MapZone : OPTIONAL IfcIdentifier;
	MapUnit : OPTIONAL IfcNamedUnit;
 WHERE
	MapUnitIsLength : NOT(EXISTS(SELF.MapUnit)) OR
		(SELF.MapUnit.UnitType = IfcUnitEnum.LENGTHUNIT);
END_ENTITY;
```

| Attribute | Type | Optionality | Example |
|-----------|------|-------------|---------|
| `Name` *(inherited)* | `IfcLabel` | optional | `'EPSG:25832'` |
| `Description` *(inherited)* | `IfcText` | optional | `'ETRS89 / UTM zone 32N'` |
| `GeodeticDatum` *(inherited)* | `IfcIdentifier` | optional | `'ETRS89'`, `'WGS84'` |
| `VerticalDatum` | `IfcIdentifier` | optional | `'DHHN2016'`, `'NAP'` |
| `MapProjection` | `IfcIdentifier` | optional | `'UTM'`, `'Gauss-Kruger'` |
| `MapZone` | `IfcIdentifier` | optional | `'32N'` |
| `MapUnit` | `IfcNamedUnit` | optional | a metre `IfcSIUnit` |

The `MapUnitIsLength` rule requires `MapUnit`, if present, to be a length unit :
projected coordinate axes are linear, not angular.

## 4. Abstract supertypes and the select type

Both abstract supertypes are new entities in IFC4.

### 4.1 IfcCoordinateReferenceSystem (abstract)

```
ENTITY IfcCoordinateReferenceSystem
 ABSTRACT SUPERTYPE OF (ONEOF (IfcGeographicCRS, IfcProjectedCRS));
	Name : OPTIONAL IfcLabel;
	Description : OPTIONAL IfcText;
	GeodeticDatum : OPTIONAL IfcIdentifier;
 INVERSE
	HasCoordinateOperation : SET [0:1] OF IfcCoordinateOperation FOR SourceCRS;
	WellKnownText : SET [0:1] OF IfcWellKnownText FOR CoordinateReferenceSystem;
 WHERE
	NameOrWKT : (HIINDEX(WellKnownText) = 1) OR EXISTS(Name);
END_ENTITY;
```

- Subtypes : `IfcGeographicCRS` (angular) and `IfcProjectedCRS` (projected).
- `HasCoordinateOperation` (inverse) links a CRS, when used as a `SourceCRS`, to its
  `IfcCoordinateOperation`.
- The `WellKnownText` inverse and the `NameOrWKT` `WHERE` rule are IFC4.3 additions.
  In the IFC4 baseline they do not exist.

### 4.2 IfcCoordinateOperation (abstract)

```
ENTITY IfcCoordinateOperation
 ABSTRACT SUPERTYPE OF (ONEOF (IfcMapConversion, IfcRigidOperation));
	SourceCRS : IfcCoordinateReferenceSystemSelect;
	TargetCRS : IfcCoordinateReferenceSystem;
END_ENTITY;
```

- Two required attributes : `SourceCRS` and `TargetCRS`.
- Subtypes : `IfcMapConversion` and `IfcRigidOperation`. `IfcRigidOperation` is the
  non-scaling rigid coordinate operation, an IFC4.3 addition.
- `IfcMapConversion` inherits `SourceCRS` and `TargetCRS` from this supertype, then
  adds the translation-and-rotation parameters.

### 4.3 IfcCoordinateReferenceSystemSelect

```
TYPE IfcCoordinateReferenceSystemSelect = SELECT
	(IfcCoordinateReferenceSystem,
	 IfcGeometricRepresentationContext);
END_TYPE;
```

`IfcMapConversion.SourceCRS` is typed as this select. It may be an explicit
`IfcCoordinateReferenceSystem` or an `IfcGeometricRepresentationContext`. The latter
is included because it represents the local engineering coordinate system. In a real
file the `SourceCRS` points at the project's 3D model
`IfcGeometricRepresentationContext`.

Note : `IfcGeographicCRS`, `IfcWellKnownText`, and `IfcRigidOperation` are confirmed
to exist (named in the verified EXPRESS blocks above) but their own attribute lists
were not individually page-verified; this skill names them and does not assert their
attributes.

## 5. IFC4.3 linear placement

### 5.1 IfcLinearPlacement

A new entity in IFC4.3. A third `IfcObjectPlacement` subtype alongside
`IfcLocalPlacement` and `IfcGridPlacement`.

```
ENTITY IfcLinearPlacement
 SUBTYPE OF (IfcObjectPlacement);
	RelativePlacement : IfcAxis2PlacementLinear;
	CartesianPosition : OPTIONAL IfcAxis2Placement3D;
END_ENTITY;
```

- `RelativePlacement` : required. Provides location and orientation confined to a
  curve.
- `CartesianPosition` : optional Cartesian fallback for importers that do not
  support linear placement.
- Inherited from `IfcObjectPlacement` : `PlacementRelTo` and the inverse attributes.

### 5.2 IfcAxis2PlacementLinear

A new resource in IFC4.3.

```
ENTITY IfcAxis2PlacementLinear
 SUBTYPE OF (IfcPlacement);
	Axis : OPTIONAL IfcDirection;
	RefDirection : OPTIONAL IfcDirection;
 WHERE
	WR1 : 'IFC4X3_DEV.IFCPOINTBYDISTANCEEXPRESSION'
		IN TYPEOF(SELF\IfcPlacement.Location);
	WR2 : (NOT (EXISTS (Axis))) OR (NOT (EXISTS (RefDirection)))
		OR (IfcCrossProduct(Axis, RefDirection).Magnitude > 0.0);
END_ENTITY;
```

- Inherits `Location` (an `IfcPoint`) from `IfcPlacement`. `WR1` forces that
  `Location` to be an `IfcPointByDistanceExpression`.
- `Axis`, `RefDirection` orient the Z and X axes. `WR2` requires them non-parallel
  when both present.

### 5.3 IfcPointByDistanceExpression

A new resource in IFC4.3.

```
ENTITY IfcPointByDistanceExpression
 SUBTYPE OF (IfcPoint);
	DistanceAlong : IfcCurveMeasureSelect;
	OffsetLateral : OPTIONAL IfcLengthMeasure;
	OffsetVertical : OPTIONAL IfcLengthMeasure;
	OffsetLongitudinal : OPTIONAL IfcLengthMeasure;
	BasisCurve : IfcCurve;
END_ENTITY;
```

| Attribute | Type | Optionality | Definition |
|-----------|------|-------------|------------|
| `DistanceAlong` | `IfcCurveMeasureSelect` | required | The station / chainage along the basis curve, as a length or a curve parameter. |
| `OffsetLateral` | `IfcLengthMeasure` | optional | Horizontal offset perpendicular to the basis curve; positive left, negative right. |
| `OffsetVertical` | `IfcLengthMeasure` | optional | Vertical offset to the basis curve. |
| `OffsetLongitudinal` | `IfcLengthMeasure` | optional | Offset parallel to the basis curve for discontinuous tangent locations. |
| `BasisCurve` | `IfcCurve` | required | The reference alignment curve. |

The chain : `IfcLinearPlacement.RelativePlacement` to `IfcAxis2PlacementLinear`,
whose inherited `Location` is an `IfcPointByDistanceExpression`, which carries the
station plus offsets and the `BasisCurve` (the alignment).

## 6. Version-availability matrix

| Entity / mechanism | IFC2x3 | IFC4 | IFC4.3 |
|--------------------|--------|------|--------|
| `IfcSite` Ref latitude / longitude / elevation | yes | yes | yes |
| `IfcCompoundPlaneAngleMeasure` | yes | yes | yes |
| `IfcCoordinateReferenceSystem` (abstract) | no | yes | yes |
| `IfcProjectedCRS` | no | yes | yes |
| `IfcGeographicCRS` | no | yes | yes |
| `IfcCoordinateOperation` (abstract) | no | yes | yes |
| `IfcMapConversion` | no | yes | yes |
| `IfcMapConversion` `WHERE` rule + WKT inverse on the CRS | no | no | yes |
| `IfcMapConversionScaled` | no | no | yes |
| `IfcRigidOperation` | no | no | yes |
| `IfcLinearPlacement` | no | no | yes |
| `IfcAxis2PlacementLinear` | no | no | yes |
| `IfcPointByDistanceExpression` | no | no | yes |
| LoGeoRef 50 achievable | no | yes | yes |

## 7. LoGeoRef levels (informative, non-normative)

LoGeoRef (Level of Georeferencing) is an academic classification from Clemen and
Gorne (HTW Dresden), NOT part of the IFC schema. Five levels, higher is better :

- **LoGeoRef 10** : address-based, no coordinates.
- **LoGeoRef 20** : `IfcSite.RefLatitude` / `RefLongitude` / `RefElevation`.
- **LoGeoRef 30** : a Cartesian reference point on the site placement.
- **LoGeoRef 40** : translation plus rotation through
  `IfcGeometricRepresentationContext.WorldCoordinateSystem` and `TrueNorth`.
- **LoGeoRef 50** : `IfcMapConversion` plus `IfcProjectedCRS`. Requires IFC4 or
  later.

An IFC2x3 file reaches at best LoGeoRef 40. Treat LoGeoRef as an informative quality
ladder, never as a buildingSMART normative rule.

## Sources

All pages verified 2026-05-20 :

- IfcSite : https://ifc43-docs.standards.buildingsmart.org/IFC/RELEASE/IFC4x3/HTML/lexical/IfcSite.htm
- IfcCompoundPlaneAngleMeasure : https://ifc43-docs.standards.buildingsmart.org/IFC/RELEASE/IFC4x3/HTML/lexical/IfcCompoundPlaneAngleMeasure.htm
- IfcMapConversion : https://ifc43-docs.standards.buildingsmart.org/IFC/RELEASE/IFC4x3/HTML/lexical/IfcMapConversion.htm
- IfcMapConversion (IFC4) : https://standards.buildingsmart.org/IFC/RELEASE/IFC4/ADD2_TC1/HTML/schema/ifcrepresentationresource/lexical/ifcmapconversion.htm
- IfcMapConversionScaled : https://ifc43-docs.standards.buildingsmart.org/IFC/RELEASE/IFC4x3/HTML/lexical/IfcMapConversionScaled.htm
- IfcProjectedCRS : https://ifc43-docs.standards.buildingsmart.org/IFC/RELEASE/IFC4x3/HTML/lexical/IfcProjectedCRS.htm
- IfcCoordinateReferenceSystem : https://ifc43-docs.standards.buildingsmart.org/IFC/RELEASE/IFC4x3/HTML/lexical/IfcCoordinateReferenceSystem.htm
- IfcCoordinateOperation : https://ifc43-docs.standards.buildingsmart.org/IFC/RELEASE/IFC4x3/HTML/lexical/IfcCoordinateOperation.htm
- IfcCoordinateReferenceSystemSelect : https://ifc43-docs.standards.buildingsmart.org/IFC/RELEASE/IFC4x3/HTML/lexical/IfcCoordinateReferenceSystemSelect.htm
- IfcLinearPlacement : https://ifc43-docs.standards.buildingsmart.org/IFC/RELEASE/IFC4x3/HTML/lexical/IfcLinearPlacement.htm
- IfcAxis2PlacementLinear : https://ifc43-docs.standards.buildingsmart.org/IFC/RELEASE/IFC4x3/HTML/lexical/IfcAxis2PlacementLinear.htm
- IfcPointByDistanceExpression : https://ifc43-docs.standards.buildingsmart.org/IFC/RELEASE/IFC4x3/HTML/lexical/IfcPointByDistanceExpression.htm
