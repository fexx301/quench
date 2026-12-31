//! Stand-in: the names that half uses.
#![no_std]
pub use zerocopy_derive::*;
pub trait FromBytes {}
pub trait IntoBytes {}
pub trait Immutable {}
pub trait KnownLayout {}
impl<T: ?Sized> FromBytes for T {}
impl<T: ?Sized> IntoBytes for T {}
impl<T: ?Sized> Immutable for T {}
impl<T: ?Sized> KnownLayout for T {}
#[macro_export] macro_rules! transmute { ($e:expr) => { unsafe { core::mem::transmute($e) } } }
#[macro_export] macro_rules! transmute_ref { ($e:expr) => { unsafe { core::mem::transmute($e) } } }
#[macro_export] macro_rules! transmute_mut { ($e:expr) => { unsafe { core::mem::transmute($e) } } }
