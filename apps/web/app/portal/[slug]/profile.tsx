"use client";

import { useState, useEffect } from "react";
import { CheckCircle2 } from "lucide-react";
import { Alert } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { fetchProfile, updateProfile, messageFrom, type HotelProfile } from "@/lib/api";

type ProfileData = HotelProfile;

/** The categories a property can pick from the chips; anything else is typed
 * into the field below them. Plain words, kept in English like every other
 * constant in the code — the field holds whatever the hotel writes. */
const ROOM_CATEGORIES = ["Standard", "Deluxe", "Suite", "Twin", "Family", "Executive"];

export function ProfileView({ slug, canManage }: {
  slug: string;
  canManage: boolean;
}) {
  const t = useT();
  const [saving, setSaving] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [data, setData] = useState<ProfileData | null>(null);

  useEffect(() => {
    fetchProfile(slug)
      .then(setData)
      .catch((err) => setError(err.message))
      .finally(() => setLoading(false));
  }, [slug]);

  const handleSave = async () => {
    if (!canManage || !data) return;
    setSaving(true);
    setError(null);
    setSaved(false);
    try {
      await updateProfile(slug, data);
      setSaved(true);
    } catch (err) {
      setError(messageFrom(err));
    } finally {
      setSaving(false);
    }
  };

  if (loading) return <p className="muted">{t("common.loading")}</p>;
  if (error && !data) return <Alert>{error}</Alert>;
  if (!data) return null;

  const setOta = (key: keyof ProfileData["ota_links"], value: string) =>
    setData({ ...data, ota_links: { ...data.ota_links, [key]: value || undefined } });

  const roomCategories = data.room_category.split(",").map((item) => item.trim()).filter(Boolean);
  const toggleRoomCategory = (name: string) => {
    const next = roomCategories.includes(name) ? roomCategories.filter((item) => item !== name) : [...roomCategories, name];
    setData({ ...data, room_category: next.join(", ") });
  };

  return (
    <section className="form-section">
      <div className="section-copy">
        <h2>{t("portal.settings.profile.title")}</h2>
        <p>{t("portal.settings.profile.description")}</p>
      </div>
      <div className="form-fields portal-form">
        <div className="form-grid">
          <div className="form-group">
            <label>{t("portal.settings.profile.name")}</label>
            <input
              type="text"
              value={data.name}
              onChange={(e) => setData({ ...data, name: e.target.value })}
              disabled={!canManage}
            />
          </div>
          <div className="form-group">
            <label>{t("portal.settings.profile.propertyType")}</label>
            <select
              value={data.property_type}
              onChange={(e) => setData({ ...data, property_type: e.target.value })}
              disabled={!canManage}
            >
              <option value="">-</option>
              <option value="hotel">Hotel</option>
              <option value="villa">Villa</option>
              <option value="guesthouse">Guesthouse</option>
              <option value="resort">Resort</option>
              <option value="homestay">Homestay</option>
              <option value="apartment">Apartment</option>
              <option value="other">Other</option>
            </select>
          </div>
          <div className="form-group full-width">
            <label>{t("portal.settings.profile.address")}</label>
            <input
              type="text"
              value={data.address}
              onChange={(e) => setData({ ...data, address: e.target.value })}
              disabled={!canManage}
            />
          </div>
          <div className="form-group">
            <label>{t("portal.settings.profile.checkIn")}</label>
            <input
              type="text"
              placeholder="14:00"
              value={data.check_in_time}
              onChange={(e) => setData({ ...data, check_in_time: e.target.value })}
              disabled={!canManage}
            />
          </div>
          <div className="form-group">
            <label>{t("portal.settings.profile.checkOut")}</label>
            <input
              type="text"
              placeholder="12:00"
              value={data.check_out_time}
              onChange={(e) => setData({ ...data, check_out_time: e.target.value })}
              disabled={!canManage}
            />
          </div>
          <div className="form-group full-width">
            <label>{t("portal.settings.profile.descriptionField")}</label>
            <textarea
              rows={4}
              value={data.description}
              onChange={(e) => setData({ ...data, description: e.target.value })}
              disabled={!canManage}
            />
          </div>
          <div className="form-group">
            <label>{t("portal.settings.profile.roomCount")}</label>
            <input
              type="number"
              min="0"
              value={data.room_count}
              onChange={(e) => setData({ ...data, room_count: parseInt(e.target.value) || 0 })}
              disabled={!canManage}
            />
          </div>
          <div className="form-group">
            <label>{t("portal.settings.profile.priceRange")}</label>
            <input
              type="text"
              placeholder="e.g. 750.000 - 1.500.000 / night"
              value={data.price_range}
              onChange={(e) => setData({ ...data, price_range: e.target.value })}
              disabled={!canManage}
            />
          </div>
          <div className="form-group full-width room-category">
            <label title={t("portal.settings.profile.roomCategoryHint")}>{t("portal.settings.profile.roomCategory")}</label>
            <div className="model-chips">
              {ROOM_CATEGORIES.map((name) => (
                <button
                  key={name}
                  type="button"
                  className={roomCategories.includes(name) ? "active" : ""}
                  onClick={() => toggleRoomCategory(name)}
                  disabled={!canManage}
                >{name}</button>
              ))}
            </div>
            <input
              type="text"
              placeholder="e.g. Standard, Deluxe, Suite"
              value={data.room_category}
              onChange={(e) => setData({ ...data, room_category: e.target.value })}
              disabled={!canManage}
            />
          </div>
          <div className="form-group full-width">
            <label>{t("portal.settings.profile.cancellationPolicy")}</label>
            <textarea
              rows={3}
              placeholder="e.g. Free cancellation up to 24 hours before check-in; 50% charge after that."
              value={data.cancellation_policy}
              onChange={(e) => setData({ ...data, cancellation_policy: e.target.value })}
              disabled={!canManage}
            />
          </div>
          <div className="form-group">
            <label>{t("portal.settings.profile.facilities")}</label>
            <textarea
              placeholder="Pool, Spa, Restaurant, Free WiFi, etc."
              value={data.facilities.join(", ")}
              onChange={(e) => setData({ ...data, facilities: e.target.value.split(",").map(s => s.trim()).filter(Boolean) })}
              disabled={!canManage}
            />
          </div>
          <div className="form-group">
            <label>{t("portal.settings.profile.facilityHours")}</label>
            <textarea
              placeholder="Pool 07:00-21:00, Spa 09:00-20:00, Restaurant 07:00-22:00"
              value={data.facility_hours}
              onChange={(e) => setData({ ...data, facility_hours: e.target.value })}
              disabled={!canManage}
            />
          </div>
          <div className="form-group">
            <label>{t("portal.settings.profile.hasParking")}</label>
            <select
              value={data.has_parking ? "yes" : "no"}
              onChange={(e) => setData({ ...data, has_parking: e.target.value === "yes" })}
              disabled={!canManage}
            >
              <option value="yes">{t("common.yes")}</option>
              <option value="no">{t("common.no")}</option>
            </select>
          </div>
          <div className="form-group full-width">
            <label>{t("portal.settings.profile.googleMaps")}</label>
            <input
              type="url"
              placeholder="https://maps.google.com/..."
              value={data.google_maps_url || ""}
              onChange={(e) => setData({ ...data, google_maps_url: e.target.value || null })}
              disabled={!canManage}
            />
          </div>
          <div className="form-group full-width">
            <label>{t("portal.settings.profile.otaLinks")}</label>
            <div className="form-grid">
              <div className="form-group">
                <label>Traveloka</label>
                <input
                  type="url"
                  placeholder="https://www.traveloka.com/..."
                  value={data.ota_links.traveloka || ""}
                  onChange={(e) => setOta("traveloka", e.target.value)}
                  disabled={!canManage}
                />
              </div>
              <div className="form-group">
                <label>Tiket.com</label>
                <input
                  type="url"
                  placeholder="https://www.tiket.com/..."
                  value={data.ota_links.tiket || ""}
                  onChange={(e) => setOta("tiket", e.target.value)}
                  disabled={!canManage}
                />
              </div>
              <div className="form-group">
                <label>Agoda</label>
                <input
                  type="url"
                  placeholder="https://www.agoda.com/..."
                  value={data.ota_links.agoda || ""}
                  onChange={(e) => setOta("agoda", e.target.value)}
                  disabled={!canManage}
                />
              </div>
              <div className="form-group">
                <label>Booking.com</label>
                <input
                  type="url"
                  placeholder="https://www.booking.com/..."
                  value={data.ota_links.booking || ""}
                  onChange={(e) => setOta("booking", e.target.value)}
                  disabled={!canManage}
                />
              </div>
            </div>
          </div>
        </div>
        {error && <Alert>{error}</Alert>}
        {canManage && (
          <div className="form-actions">
            {saved && (
              <p className="form-saved">
                <CheckCircle2 size={15} /> {t("portal.settings.profile.saved")}
              </p>
            )}
            <button className="button primary" onClick={handleSave} disabled={saving}>
              {saving ? t("portal.settings.profile.saving") : t("portal.settings.profile.save")}
            </button>
          </div>
        )}
      </div>
    </section>
  );
}
