//! Stand-in: the same lazily made values, from the standard library.
#[macro_export]
macro_rules! lazy_static {
    ($($(#[$a:meta])* $v:vis static ref $name:ident : $t:ty = $e:expr;)*) => {
        $($(#[$a])* $v static $name: std::sync::LazyLock<$t> = std::sync::LazyLock::new(|| $e);)*
    };
}
