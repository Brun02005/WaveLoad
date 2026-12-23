<?xml version="1.0" encoding="utf-8"?>
<xsl:stylesheet version="1.0" xmlns:xsl="http://www.w3.org/1999/XSL/Transform"
                xmlns:w="http://schemas.microsoft.com/wix/2006/wi">
  <!-- Numba genera código específico de la CPU de la máquina de compilación. -->
  <xsl:key name="cache" match="w:Directory[@Name='__pycache__']//w:Component" use="@Id"/>
  <xsl:template match="@*|node()">
    <xsl:copy><xsl:apply-templates select="@*|node()"/></xsl:copy>
  </xsl:template>
  <xsl:template match="w:Directory[@Name='__pycache__']|w:ComponentRef[key('cache', @Id)]"/>
</xsl:stylesheet>
