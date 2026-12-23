package com.shopkart.ci

class SemVer implements Serializable {
    int major, minor, patch

    static SemVer parse(String v) {
        def m = (v =~ /^v?(\d+)\.(\d+)\.(\d+)$/)
        if (!m.matches()) throw new IllegalArgumentException("not semver: ${v}")
        new SemVer(major: m[0][1] as int, minor: m[0][2] as int, patch: m[0][3] as int)
    }

    SemVer bump(String part) {
        switch (part) {
            case 'major': return new SemVer(major: major + 1, minor: 0, patch: 0)
            case 'minor': return new SemVer(major: major, minor: minor + 1, patch: 0)
            default:      return new SemVer(major: major, minor: minor, patch: patch + 1)
        }
    }

    String toString() { "${major}.${minor}.${patch}" }
}
