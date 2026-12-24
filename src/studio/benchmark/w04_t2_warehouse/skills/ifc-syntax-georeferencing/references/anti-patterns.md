# Anti-Patterns : IFC Georeferencing

Each entry is a concrete failure mode this skill prevents, the rule or version
reason it violates, and the correct form. All entity, attribute, and rule names are
verified against the buildingSMART specification (see `methods.md`).

## 1. Using IfcSite latitude as precise georeferencing

WRONG : a model is positioned for survey, GIS hand-off, or infrastructure
coordination using only `IfcSite.RefLatitude` and `RefLongitude`.

WHY IT FAILS : the `IfcSite` specification states explicitly that these attributes
are "not meant to replace precise georeferencing". They locate a single point, carry
no grid rotation, and mix an angular WGS84 datum with a flat Cartesian engineering
model. A consumer cannot reconstruct projected eastings and northings, nor the
bearing onto a map, from the site point alone.

RIGHT : use `IfcMapConversion` plus `IfcProjectedCRS` whenever accuracy matters.
Reserve `IfcSite` reference coordinates for coarse uses such as sun-shading.

## 2. Wrong transformation order

WRONG : the map conversion is applied as translate-then-rotate, or rotate-then-scale,
or the 4x4 matrix is composed in any order other than `T * R * S`.

WHY IT FAILS : the `IfcMapConversion` specification fixes the order as scale, then
anti-clockwise rotation about Z, then translation. Translating before rotating
rotates the already-placed model about the map origin; rotating before scaling
scales an already-rotated frame. Either mis-places every element in the model.

RIGHT : apply scale first, then the anti-clockwise Z rotation
(`theta = arctan(XAxisOrdinate / XAxisAbscissa)`), then the
`(Eastings, Northings, OrthogonalHeight)` translation. Compose the matrix as
`T * R * S`, translation outermost.

## 3. Clockwise instead of anti-clockwise rotation

WRONG : the map-conversion rotation is applied clockwise.

WHY IT FAILS : the specification states the rotation about the Z axis is
anti-clockwise. A clockwise rotation mirrors the model's bearing : the model ends up
rotated by `-theta` instead of `+theta`, reflected across the map easting axis.

RIGHT : rotate anti-clockwise (the mathematically positive direction) by the angle
derived from the X-axis direction pair.

## 4. Inconsistent sign in IfcCompoundPlaneAngleMeasure

WRONG : a southern or western coordinate mixes positive and negative components,
e.g. `RefLatitude = (-51, 30, 26)`.

WHY IT FAILS : `IfcCompoundPlaneAngleMeasure` carries a `WHERE` rule requiring all
non-zero components to share one sign. `(-51, 30, 26)` mixes signs and is a schema
violation that the buildingSMART validation service flags.

RIGHT : make every non-zero component carry the same sign. A latitude of 51 degrees
30 minutes 26 seconds south is `(-51, -30, -26)`.

## 5. Targeting IfcMapConversion at a non-projected CRS

WRONG : `IfcMapConversion.TargetCRS` is set to an `IfcGeographicCRS` or any
non-projected CRS.

WHY IT FAILS : the `TargetCRSOnlyProjected` `WHERE` rule on `IfcMapConversion`
(IFC4.3) requires `TargetCRS` to be an `IfcProjectedCRS`. An angular geographic CRS
has no metric eastings and northings for the conversion's translation to land in.

RIGHT : always set `TargetCRS` to an `IfcProjectedCRS`. A map conversion converts
into a projected CRS, never into a geographic one.

## 6. Expecting georeferencing entities in IFC2x3

WRONG : an `IfcMapConversion`, `IfcProjectedCRS`, `IfcLinearPlacement`, or
`IfcMapConversionScaled` is emitted into an IFC2x3 file.

WHY IT FAILS : `IfcMapConversion`, `IfcProjectedCRS`, `IfcCoordinateOperation`, and
`IfcCoordinateReferenceSystem` are new entities in IFC4. `IfcLinearPlacement`,
`IfcAxis2PlacementLinear`, `IfcPointByDistanceExpression`, and
`IfcMapConversionScaled` are IFC4.3 additions. None exists in the IFC2x3 schema, so
the file fails validation against IFC2x3.

RIGHT : for an IFC2x3 file, use the legacy `IfcSite` reference point plus an
approximate `TrueNorth` on the representation context (LoGeoRef 40 at best). Use the
precise entities only in IFC4 and IFC4.3 files.

## 7. Omitting the X-axis direction on a rotated model

WRONG : `XAxisAbscissa` and `XAxisOrdinate` are both omitted from an
`IfcMapConversion` even though the model's local X axis is not parallel to map
easting.

WHY IT FAILS : when both X-axis components are absent the consumer applies no
rotation. A model that is rotated relative to the map grid is then placed with the
wrong bearing, silently : no error is raised, the model is simply mis-oriented.

RIGHT : populate `XAxisAbscissa` and `XAxisOrdinate` whenever the model is rotated
relative to map north. Omit them only when the local X axis is genuinely parallel to
map easting.

## 8. MapUnit set to an angular unit

WRONG : `IfcProjectedCRS.MapUnit` is set to a plane-angle unit.

WHY IT FAILS : the `MapUnitIsLength` `WHERE` rule requires `MapUnit`, if present, to
have `UnitType = IfcUnitEnum.LENGTHUNIT`. Projected coordinate axes are linear; an
angular unit on them is a schema violation.

RIGHT : set `MapUnit` to a length unit (a metre `IfcSIUnit`), or omit it.

## 9. Authoring geometry at raw projected coordinates

WRONG : building geometry is authored directly at projected eastings and northings,
with `IfcCartesianPoint` coordinates in the millions of metres.

WHY IT FAILS : large coordinate values destroy floating-point precision in
downstream geometry kernels. A 32-bit float has roughly 7 significant digits; a
coordinate of `5429836.456` already consumes them all, leaving no precision for
millimetre detail. Tessellation, boolean operations, and clash detection degrade.

RIGHT : author geometry near a local origin, coordinates in the metre-to-kilometre
range, and express the real-world offset only through `IfcMapConversion.Eastings`
and `Northings`.

## 10. Omitting the IfcLinearPlacement Cartesian fallback

WRONG : an IFC4.3 infrastructure model ships `IfcLinearPlacement` instances with
`CartesianPosition = $`.

WHY IT FAILS : `CartesianPosition` is the optional Cartesian fallback for importing
applications that do not implement linear referencing. With it absent, such a
consumer has no Cartesian frame for the object and cannot place it at all : the
object is invisible in a geometry-only viewer.

RIGHT : always write `CartesianPosition` (an `IfcAxis2Placement3D`) alongside the
linear `RelativePlacement`.

## 11. Treating LoGeoRef as a normative requirement

WRONG : a file is reported as "schema invalid" or "non-compliant" because it reaches
only a low LoGeoRef level.

WHY IT FAILS : LoGeoRef is an informative academic classification (Clemen and
Gorne), not part of the IFC schema and not a buildingSMART normative standard. A
file at LoGeoRef 20 is fully schema-valid; it is simply coarsely georeferenced.

RIGHT : present LoGeoRef as a useful quality ladder for describing georeferencing
completeness. Never cite it as a schema rule or a validation failure.
