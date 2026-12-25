# Examples : IFC Georeferencing Syntax

Worked STEP physical file scenarios for the georeferencing entities. Entity numbers
(`#n`) are illustrative; the cross-references between them are what matters. The
precise easting/northing values are illustrative. The structure (which entity
references which, which attributes are populated, the `WHERE`-rule compliance) is
consistent with every verified schema page in `methods.md`.

## 1. Legacy site coordinates (all IFC versions)

A site at roughly 52 degrees 18 minutes 36 seconds north, 6 degrees 53 minutes
24 seconds east, 12 m above sea level. This is coarse georeferencing : it pins one
point and carries no map rotation.

```
#10=IFCSITE('1aBcDeFgHiJkLmNoPqRsTu',#5,'Site',$,$,#11,$,$,.ELEMENT.,
    (52,18,36),(6,53,24),12.,$,$);
```

`RefLatitude` is the compound angle `(52,18,36)`, `RefLongitude` is `(6,53,24)`,
`RefElevation` is `12.`. All three latitude components are positive (north of the
equator) and all three longitude components are positive (east of the zero
meridian).

A southern, western site instead uses all-negative components :

```
/* 33 deg 52 min 04 sec SOUTH, 18 deg 25 min 26 sec EAST */
RefLatitude  = (-33,-52,-4)
RefLongitude = (18,25,26)
```

Every non-zero component of one measure shares its sign. `(-33,52,4)` would violate
the sign-consistency `WHERE` rule.

## 2. A complete precise georeferencing block (IFC4 / IFC4.3)

An `IfcProjectedCRS` for ETRS89 / UTM zone 32N and an `IfcMapConversion` whose
`SourceCRS` is the project's 3D model `IfcGeometricRepresentationContext`. This is
the canonical LoGeoRef 50 setup.

```step
/* The 3D model representation context : the local engineering CRS */
#100=IFCGEOMETRICREPRESENTATIONCONTEXT($,'Model',3,1.0E-5,#101,#102);
#101=IFCAXIS2PLACEMENT3D(#103,$,$);
#102=IFCDIRECTION((0.0,1.0));            /* TrueNorth (approximate) */
#103=IFCCARTESIANPOINT((0.0,0.0,0.0));

/* Target projected CRS : ETRS89 / UTM zone 32N */
#200=IFCPROJECTEDCRS(
       'EPSG:25832',                     /* Name */
       'ETRS89 / UTM zone 32N',          /* Description */
       'ETRS89',                         /* GeodeticDatum */
       'DHHN2016',                       /* VerticalDatum */
       'UTM',                            /* MapProjection */
       '32N',                            /* MapZone */
       #201);                            /* MapUnit -> metre */
#201=IFCSIUNIT(*,.LENGTHUNIT.,$,.METRE.);

/* The map conversion : local engineering CRS -> projected CRS */
#300=IFCMAPCONVERSION(
       #100,             /* SourceCRS  -> the IfcGeometricRepresentationContext */
       #200,             /* TargetCRS  -> the IfcProjectedCRS */
       456789.123,       /* Eastings         : local origin easting in metres */
       5429836.456,      /* Northings        : local origin northing in metres */
       52.310,           /* OrthogonalHeight : local origin height */
       0.99984769515639, /* XAxisAbscissa    : easting component of local X */
       0.01745240643728, /* XAxisOrdinate    : northing component of local X */
       1.0);             /* Scale            : 1.0 (units identical) */
```

Compliance checks :

- `IfcGeometricRepresentationContext` (`#100`) is valid as `SourceCRS` because
  `IfcCoordinateReferenceSystemSelect` permits it.
- The `IfcMapConversion` `TargetCRSOnlyProjected` rule is satisfied : `#200` is an
  `IfcProjectedCRS`.
- The `IfcProjectedCRS` `MapUnitIsLength` rule is satisfied : `#201` is a length
  unit.
- `XAxisAbscissa` and `XAxisOrdinate` form a near-unit-length 2D direction; together
  they encode a grid bearing of about 1 degree.

## 3. Reading a point through the transformation

Given the map conversion `#300` above, a local geometry point `(x, y, z)` becomes a
map coordinate in ETRS89 / UTM 32N by applying, in order :

```
1. SCALE     : (x, y, z) * 1.0                       (Scale = 1.0)
2. ROTATE    : anti-clockwise about Z by
               theta = arctan(0.01745240643728 / 0.99984769515639)
                     ~ 1 degree
3. TRANSLATE : add (456789.123, 5429836.456, 52.310)
```

The composed matrix is `T * R * S` with translation outermost. A local origin
`(0, 0, 0)` maps straight to `(456789.123, 5429836.456, 52.310)`.

ALWAYS apply scale, then rotation, then translation. Translating before rotating
would rotate the already-placed model about the map origin and mis-place every
element.

## 4. A map conversion with no rotation

When the model's local X axis is parallel to map easting, the X-axis direction may
be omitted. The consumer then applies no rotation.

```
#300=IFCMAPCONVERSION(#100,#200,456789.123,5429836.456,52.310,$,$,1.0);
```

`XAxisAbscissa` and `XAxisOrdinate` are `$`. This is correct ONLY when the model is
genuinely aligned to map north. NEVER omit them on a rotated model : the model is
then silently mis-oriented.

## 5. Per-axis scaling with IfcMapConversionScaled (IFC4.3 only)

For a projected CRS with direction-dependent scale distortion :

```
#300=IFCMAPCONVERSIONSCALED(
       #100,#200,           /* SourceCRS, TargetCRS */
       456789.123,5429836.456,52.310,
       0.99984769515639,0.01745240643728,
       1.0,                 /* Scale (inherited, uniform) */
       0.99996,             /* FactorX */
       0.99996,             /* FactorY */
       1.0);                /* FactorZ */
```

`IfcMapConversionScaled` inherits all six `IfcMapConversion` attributes and adds the
three required per-axis factors. It exists only in IFC4.3.

## 6. Linear placement of an infrastructure object (IFC4.3 only)

A road sign placed at station 12450.0 along an alignment, 3.5 m to the right of the
alignment centre line.

```step
/* the alignment curve acts as the basis curve */
#400=IFCALIGNMENT(...);                  /* the alignment, BasisCurve target */

/* the point : station 12450.0, 3.5 m right (negative lateral offset) */
#410=IFCPOINTBYDISTANCEEXPRESSION(
       IFCLENGTHMEASURE(12450.0),        /* DistanceAlong : the station */
       -3.5,                             /* OffsetLateral : 3.5 m right */
       0.0,                              /* OffsetVertical */
       $,                                /* OffsetLongitudinal */
       #401);                            /* BasisCurve : the alignment curve */

/* the linear axis placement; its Location is the point-by-distance */
#420=IFCAXIS2PLACEMENTLINEAR(#410,$,$);

/* the linear placement, with a Cartesian fallback */
#430=IFCLINEARPLACEMENT($,#420,#440);
#440=IFCAXIS2PLACEMENT3D(#441,$,$);      /* CartesianPosition fallback */
#441=IFCCARTESIANPOINT((1245.0,872.3,0.0));
```

Reading the chain : `IfcLinearPlacement` (`#430`) has `RelativePlacement = #420`, an
`IfcAxis2PlacementLinear`, whose inherited `Location` is the
`IfcPointByDistanceExpression` (`#410`). `OffsetLateral = -3.5` puts the sign 3.5 m
to the right (negative values are right, positive are left). `CartesianPosition`
(`#440`) is the fallback.

ALWAYS write `CartesianPosition` : a consumer without linear-referencing support
uses it to place the object. NEVER ship `#430` with `CartesianPosition = $` when the
object must be visible to geometry-only viewers.

## 7. What an IFC2x3 file can do

IFC2x3 has no `IfcMapConversion` and no `IfcProjectedCRS`. The best available
georeferencing is the legacy site point plus an approximate true-north direction on
the representation context :

```
/* IFC2x3 : site reference point */
#10=IFCSITE('guid',#5,'Site',$,$,#11,$,$,.ELEMENT.,(52,18,36),(6,53,24),12.,$,$);

/* IFC2x3 : approximate north on the 3D representation context */
#100=IFCGEOMETRICREPRESENTATIONCONTEXT($,'Model',3,1.0E-5,#101,#102);
#102=IFCDIRECTION((0.30,0.95));          /* TrueNorth, approximate bearing */
```

This reaches LoGeoRef 40 at best. NEVER add an `IfcMapConversion` to an IFC2x3 file :
the entity does not exist in the IFC2x3 schema and the file fails validation.
